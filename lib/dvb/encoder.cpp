#include <sys/select.h>
#include <errno.h>
#include <sstream>
#include <unistd.h>
#include <string.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <sys/ioctl.h>

#include <lib/base/eerror.h>
#include <lib/base/init.h>
#include <lib/base/init_num.h>
#include <lib/base/wrappers.h>
#include <lib/base/cfile.h>
#include <lib/nav/core.h>
#include <lib/dvb/encoder.h>
#include <lib/dvb/pmt.h>
#include <lib/service/service.h>
#include <lib/service/servicehdmi.h>
#include <gst/gst.h>


#ifndef DREAMSOURCE_PIPE_SIZE
#define DREAMSOURCE_PIPE_SIZE (1024 * 1024)
#endif

namespace {

static const int dreamsource_input_mode_hdmi_in = 1;

static bool dreamsource_backend_available()
{
	return access("/dev/venc0", R_OK | W_OK) == 0 &&
		access("/dev/aenc0", R_OK | W_OK) == 0;
}

static bool dreamsource_create_pipe(int fds[2])
{
	if (pipe(fds) < 0)
		return false;
	int flags = fcntl(fds[0], F_GETFD);
	if (flags >= 0)
		fcntl(fds[0], F_SETFD, flags | FD_CLOEXEC);
	flags = fcntl(fds[1], F_GETFD);
	if (flags >= 0)
		fcntl(fds[1], F_SETFD, flags | FD_CLOEXEC);
#ifdef F_SETPIPE_SZ
	if (fcntl(fds[1], F_SETPIPE_SZ, DREAMSOURCE_PIPE_SIZE) < 0)
		eDebug("[eEncoder][Dreamsource] pipe size unchanged: errno=%d (%s)", errno, strerror(errno));
#endif
	return true;
}

static bool dreamsource_have_factory(const char *name)
{
	GstElementFactory *factory = gst_element_factory_find(name);
	if (!factory)
	{
		eWarning("[eEncoder][Dreamsource] required GStreamer element '%s' is unavailable", name);
		return false;
	}
	gst_object_unref(factory);
	return true;
}

static bool dreamsource_gstreamer_ready()
{
	GError *error = NULL;
	if (!gst_init_check(NULL, NULL, &error))
	{
		eWarning("[eEncoder][Dreamsource] GStreamer initialization failed: %s",
			error ? error->message : "unknown error");
		if (error)
			g_error_free(error);
		return false;
	}
	return dreamsource_have_factory("dreamvideosource") &&
		dreamsource_have_factory("dreamaudiosource") &&
		dreamsource_have_factory("h264parse") &&
		dreamsource_have_factory("aacparse") &&
		dreamsource_have_factory("mpegtsmux") &&
		dreamsource_have_factory("fdsink");
}

static std::string dreamsource_pipeline_description(int fd, int bitrate)
{
	/* Let dreamvideosource negotiate its native HDMI-IN caps. */
	int bitrate_kbit = bitrate > 0 ? (bitrate > 10000 ? bitrate / 1000 : bitrate) : 8000;

	std::ostringstream pipeline;
	pipeline << "mpegtsmux name=mux alignment=7 ! fdsink name=recordingsink fd=" << fd << " sync=false async=false "
		<< "dreamvideosource name=dreamvideosource0 bitrate=" << bitrate_kbit << " input-mode="
		<< dreamsource_input_mode_hdmi_in << " ! "
		<< "h264parse name=videoparser config-interval=-1";
	GstElementFactory *timestamper = gst_element_factory_find("h264timestamper");
	if (timestamper)
	{
		pipeline << " ! h264timestamper name=videotimestamper";
		gst_object_unref(timestamper);
	}
	pipeline << " ! video/x-h264,stream-format=byte-stream,alignment=au ! "
		<< "queue name=videoqueue max-size-buffers=0 max-size-bytes=0 max-size-time=5000000000 ! mux. "
		<< "dreamaudiosource name=dreamaudiosource0 bitrate=96 input-mode="
		<< dreamsource_input_mode_hdmi_in << " ! aacparse name=audioparser ! "
		<< "audio/mpeg,mpegversion=4,stream-format=adts,rate=48000 ! "
		<< "queue name=audioqueue max-size-buffers=0 max-size-bytes=0 max-size-time=5000000000 ! mux.";
	return pipeline.str();
}

static void dreamsource_log_message(GstMessage *message)
{
	if (!message)
		return;
	if (GST_MESSAGE_TYPE(message) == GST_MESSAGE_ERROR)
	{
		GError *error = NULL;
		gchar *debug = NULL;
		gst_message_parse_error(message, &error, &debug);
		eWarning("[eEncoder][Dreamsource] GStreamer error: %s",
			error ? error->message : "unknown error");
		if (debug)
			eWarning("[eEncoder][Dreamsource] GStreamer debug: %s", debug);
		if (error)
			g_error_free(error);
		if (debug)
			g_free(debug);
	}
	else if (GST_MESSAGE_TYPE(message) == GST_MESSAGE_EOS)
		eDebug("[eEncoder][Dreamsource] GStreamer pipeline reached EOS");
}

} // namespace

DEFINE_REF(eEncoder);

eEncoder *eEncoder::instance = NULL;

eEncoder *eEncoder::getInstance()
{
	return instance;
}

eEncoder::eEncoder()
{
	int decoder_index;
	ePtr<iServiceHandler> service_center;
	eNavigation *navigation_instance_normal, *navigation_instance_alternative;

	instance = this;
	eServiceCenter::getInstance(service_center);
	bcm_encoder = false;
	dreamsource_encoder = false;

	if(service_center)
	{
		bcm_encoder = bool(CFile("/dev/bcm_enc0", "r"));

		/*
		 * The Broadcom transcoding engine does not transfer the data to the encoder
		 * itself, so we need to start a thread to do that. Therefore there is no
		 * use to connect a (valid) decoder device. Even more it won't work because
		 * we can't open the encoder when more than two (main, PiP) decoders are in
		 * use. The encoder is reported as "busy" then. That's why we use dummy values
		 * here (4 onwards).
		 *
		 * OTOH the "xtrend" transcoding engine has the video decoder connected to
		 * the selected encoder internally. So we need to use the right decoder,
		 * connected to the selected encoder. This is usually 2 -> 0, 3 -> 1.
		 *
		 * To complicate matters even more, Broadcom transcoding uses the "xtrend"
		 * interface when recording from HDMI input, so we need to always construct
		 * two navigation instances, one with the normal, usual video decoder
		 * connected for "xtrend" transcoding and for HDMI input, and one with the
		 * dummy video decoder for Broadcom transcoding.
		 */

		for(int index = 0; index < 4; index++) // increase this if machines appear with more than 4 encoding engines
		{
			char filename[64];

			snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/decoder", index);

			if (CFile::parseInt(&decoder_index, filename) < 0)
				break;

			/* the connected video decoder for "Xtrend" transcoding / encoding or for Broadcom HDMI recording */
			if((navigation_instance_normal = new eNavigation(service_center, decoder_index)) == nullptr)
				break;

			if(bcm_encoder)
			{
				/* use a non-existing (+4) video decoder for Broadcom transcoding, we don't want a decoder there */
				if((navigation_instance_alternative = new eNavigation(service_center, index + 4)) == nullptr)
					break;
			}
			else
				navigation_instance_alternative = nullptr;

			encoder.push_back(EncoderContext(navigation_instance_normal, navigation_instance_alternative));
		}

#if defined(HWDM900) || defined(HWDM920)
		if (encoder.empty() && dreamsource_backend_available())
		{
			eDebug("[eEncoder] registering Dreamsource HDMI-IN encoder backend");
			eNavigation *navigation_instance_normal = new eNavigation(service_center, 0);
			if (navigation_instance_normal)
			{
				encoder.push_back(EncoderContext(navigation_instance_normal, nullptr));
				encoder.back().backend = EncoderContext::backend_dreamsource;
				dreamsource_encoder = true;
			}
		}
#endif
	}
}

eEncoder::~eEncoder()
{
	for(int encoder_index = 0; encoder_index < (int)encoder.size(); encoder_index++)
	{
		encoder[encoder_index].state = EncoderContext::state_destroyed;
		encoder[encoder_index].navigation_instance = nullptr;
		encoder[encoder_index].navigation_instance_normal = nullptr; /* apparently we're not allowed to delete */
		encoder[encoder_index].navigation_instance_alternative = nullptr; /* apparently we're not allowed to delete */
	}

	instance = nullptr;
}

int eEncoder::allocateEncoder(const std::string &serviceref, int &buffersize,
		int bitrate, int width, int height, int framerate, int interlaced, int aspectratio,
		const std::string &vcodec, const std::string &acodec)
{
	static const char fileref[] = "1:0:1:0:0:0:0:0:0:0:";
	int encoder_index;
	char filename[128];
	std::string source_file;
	const char *vcodec_node;
	const char *acodec_node;

	eDebug("[eEncoder] allocateEncoder serviceref=%s bitrate=%d width=%d height=%d vcodec=%s acodec=%s",
			serviceref.c_str(), bitrate, width, height, vcodec.c_str(), acodec.c_str());

	// extract file path from serviceref, this is needed for Broadcom file transcoding
	if(serviceref.compare(0, sizeof(fileref) - 1, std::string(fileref), 0, std::string::npos) == 0)
		source_file = serviceref.substr(sizeof(fileref) - 1, std::string::npos);

	eDebug("[allocateEncoder] serviceref: %s", serviceref.c_str());
	eDebug("[allocateEncoder] serviceref substr: %s", serviceref.substr(0, sizeof(fileref) - 1).c_str());
	eDebug("[allocateEncoder] source_file: \"%s\"", source_file.c_str());

	for(encoder_index = 0; encoder_index < (int)encoder.size(); encoder_index++)
		if(encoder[encoder_index].state == EncoderContext::state_idle)
			break;

	if(encoder_index >= (int)encoder.size())
	{
		eWarning("[eEncoder] no encoders free");
		return(-1);
	}


	if (encoder[encoder_index].backend == EncoderContext::backend_dreamsource)
	{
		int pipe_fds[2] = { -1, -1 };
		eServiceReference ref(serviceref);
		if (!ref || ref.type != eServiceFactoryHDMI::id)
		{
			eWarning("[eEncoder][Dreamsource] backend is reserved for HDMI-IN recording");
			return -1;
		}
		if ((!vcodec.empty() && vcodec != "h264") || (!acodec.empty() && acodec != "aac"))
		{
			eWarning("[eEncoder][Dreamsource] only H.264 video and AAC audio are supported");
			return -1;
		}
		if (!dreamsource_gstreamer_ready())
			return -1;
		if (!dreamsource_create_pipe(pipe_fds))
		{
			eWarning("[eEncoder][Dreamsource] pipe creation failed: errno=%d (%s)", errno, strerror(errno));
			return -1;
		}

		EncoderContext &slot = encoder[encoder_index];
		slot.navigation_instance = slot.navigation_instance_normal;
		slot.encoder_fd = pipe_fds[0];
		slot.output_fd = pipe_fds[1];
		slot.file_fd = -1;
		slot.bitrate = bitrate;
		slot.width = width > 0 ? width : 1280;
		slot.height = height > 0 ? height : 720;
		slot.framerate = framerate > 0 ? framerate : 50000;
		slot.input_mode = dreamsource_input_mode_hdmi_in;

		if (!slot.navigation_instance || slot.navigation_instance->playService(serviceref) < 0)
		{
			eWarning("[eEncoder][Dreamsource] navigation playService failed");
			close(pipe_fds[0]);
			close(pipe_fds[1]);
			slot.encoder_fd = slot.output_fd = -1;
			slot.navigation_instance = nullptr;
			return -1;
		}

		buffersize = 188 * 256;
		slot.state = EncoderContext::state_running;
		if (slot.run())
		{
			eWarning("[eEncoder][Dreamsource] failed to start encoder thread");
			slot.navigation_instance->stopService();
			close(pipe_fds[0]);
			close(pipe_fds[1]);
			slot.encoder_fd = slot.output_fd = -1;
			slot.navigation_instance = nullptr;
			slot.state = EncoderContext::state_idle;
			return -1;
		}
		eDebug("[eEncoder][Dreamsource] HDMI-IN encoder started fd=%d %dx%d bitrate=%d framerate=%d",
			slot.encoder_fd, slot.width, slot.height, slot.bitrate, slot.framerate);
		return slot.encoder_fd;
	}

	if(bcm_encoder)
	{
		vcodec_node = "video_codec";
		acodec_node = "audio_codec";
		encoder[encoder_index].navigation_instance = encoder[encoder_index].navigation_instance_alternative;
	}
	else
	{
		vcodec_node = "vcodec";
		acodec_node = "acodec";
		encoder[encoder_index].navigation_instance = encoder[encoder_index].navigation_instance_normal;
	}

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/bitrate", encoder_index);
	CFile::writeInt(filename, bitrate);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/width", encoder_index);
	CFile::writeInt(filename, width);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/height", encoder_index);
	CFile::writeInt(filename, height);

	if(bcm_encoder)
	{
		snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/display_format", encoder_index);

		if(height > 576)
			CFile::write(filename, "720p");
		else
			if(height > 480)
				CFile::write(filename, "576p");
			else
				CFile::write(filename, "480p");
	}

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/framerate", encoder_index);
	CFile::writeInt(filename, framerate);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/interlaced", encoder_index);
	CFile::writeInt(filename, interlaced);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/aspectratio", encoder_index);
	CFile::writeInt(filename, aspectratio);

	if(!vcodec.empty())
	{
		snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s_choices", encoder_index, vcodec_node);
		if (CFile::contains_word(filename, vcodec))
		{
			snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s", encoder_index, vcodec_node);
			CFile::write(filename, vcodec.c_str());
		}
	}

	if(!acodec.empty())
	{
		snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s_choices", encoder_index, acodec_node);
		if (CFile::contains_word(filename, acodec))
		{
			snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s", encoder_index, acodec_node);
			CFile::write(filename, acodec.c_str());
		}
	}

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/apply", encoder_index);
	CFile::writeInt(filename, 1);

	if(source_file.empty())
		encoder[encoder_index].file_fd = -1;
	else
	{
		if((encoder[encoder_index].file_fd = open(source_file.c_str(), O_RDONLY, 0)) < 0)
		{
			eWarning("[eEncoder] open source file failed");
			return(-1);
		}
	}

	snprintf(filename, sizeof(filename), "/dev/%s%d", bcm_encoder ? "bcm_enc" : "encoder", encoder_index);

	if((encoder[encoder_index].encoder_fd = open(filename, bcm_encoder ? O_RDWR : O_RDONLY)) < 0)
	{
		eWarning("[eEncoder] open encoder failed");
		return(-1);
	}

	if(bcm_encoder)
	{
		buffersize = 188 * 256; /* broadcom magic value */
		encoder[encoder_index].state = EncoderContext::state_wait_pmt;

		switch(encoder_index)
		{
			case(0):
			{
				encoder[encoder_index].navigation_instance->connectEvent(sigc::mem_fun(*this, &eEncoder::navigation_event_0), m_nav_event_connection_0);
				break;
			}

			case(1):
			{
				encoder[encoder_index].navigation_instance->connectEvent(sigc::mem_fun(*this, &eEncoder::navigation_event_1), m_nav_event_connection_1);
				break;
			}

			default:
			{
				eWarning("[eEncoder] only encoder 0 and encoder 1 implemented");
				close(encoder[encoder_index].encoder_fd);
				encoder[encoder_index].encoder_fd = -1;
				return(-1);
				break;
			}
		}
	}
	else
	{
		buffersize = -1;
		encoder[encoder_index].state = EncoderContext::state_running;
	}

	if(encoder[encoder_index].navigation_instance->playService(serviceref) < 0)
	{
		eWarning("[eEncoder] navigation->playservice failed");
		return(-1);
	}

	return(encoder[encoder_index].encoder_fd);
}

int eEncoder::allocateHDMIEncoder(const std::string &serviceref, int &buffersize)
{
	if (dreamsource_encoder)
		return allocateEncoder(serviceref, buffersize, 8 * 1024 * 1024, 1280, 720, 50000, 0, 0, "h264", "aac");

	/* these are hardcoded because they're ignored anyway */

	static const int hdmi_encoding_bitrate = 100000;
	static const int hdmi_encoding_width = 1280;
	static const int hdmi_encoding_height = 720;
	static const int hdmi_encoding_framerate = 25000;
	static const int hdmi_encoding_interlaced = 0;
	static const int hdmi_encoding_aspect_ratio = 0;
	static const char *hdmi_encoding_vcodec = "h264";
	static const char *hdmi_encoding_acodec = "aac";

	char filename[128];
	const char *vcodec_node;
	const char *acodec_node;

	if(bcm_encoder)
	{
		vcodec_node = "video_codec";
		acodec_node = "audio_codec";
		buffersize = 188 * 256; /* broadcom magic value */
	}
	else
	{
		vcodec_node = "vcodec";
		acodec_node = "acodec";
		buffersize = -1;
	}

	/* both systems can only use the first encoder for HDMI recording */

	if((encoder.size() < 1) || (encoder[0].state != EncoderContext::state_idle))
	{
		eWarning("[eEncoder] no encoders free");
		return(-1);
	}

	encoder[0].navigation_instance = encoder[0].navigation_instance_normal;

	CFile::writeInt("/proc/stb/encoder/0/bitrate", hdmi_encoding_bitrate);
	CFile::writeInt("/proc/stb/encoder/0/width", hdmi_encoding_width);
	CFile::writeInt("/proc/stb/encoder/0/height", hdmi_encoding_height);

	if(bcm_encoder)
		CFile::write("/proc/stb/encoder/0/display_format", "720p");

	CFile::writeInt("/proc/stb/encoder/0/framerate", hdmi_encoding_framerate);
	CFile::writeInt("/proc/stb/encoder/0/interlaced", hdmi_encoding_interlaced);
	CFile::writeInt("/proc/stb/encoder/0/aspectratio", hdmi_encoding_aspect_ratio);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s", 0, vcodec_node);
	CFile::write(filename, hdmi_encoding_vcodec);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/%s", 0, acodec_node);
	CFile::write(filename, hdmi_encoding_acodec);

	snprintf(filename, sizeof(filename), "/proc/stb/encoder/%d/apply", 0);
	CFile::writeInt(filename, 1);

	if(encoder[0].navigation_instance->playService(serviceref) < 0)
	{
		eWarning("[eEncoder] navigation->playservice failed");
		return(-1);
	}

	snprintf(filename, sizeof(filename), "/dev/%s%d", "encoder", 0);

	if((encoder[0].encoder_fd = open(filename, O_RDONLY)) < 0)
	{
		eWarning("[eEncoder] open encoder failed");
		return(-1);
	}

	encoder[0].state = EncoderContext::state_running;

	return(encoder[0].encoder_fd);
}

void eEncoder::freeEncoder(int encoderfd)
{
	int encoder_index;
	ePtr<iPlayableService> service;
	ePtr<iTapService> tservice;

	if(encoderfd < 0)
	{
		eWarning("[eEncoder] trying to release incorrect encoder %d", encoderfd);
		return;
	}

	for(encoder_index = 0; encoder_index < (int)encoder.size(); encoder_index++)
		if(encoder[encoder_index].encoder_fd == encoderfd)
			break;

	if(encoder_index >= (int)encoder.size())
	{
		eWarning("[eEncoder] encoder with fd=%d not found", encoderfd);
		return;
	}

	switch(encoder[encoder_index].state)
	{
		case(EncoderContext::state_idle):
		case(EncoderContext::state_finishing):
		case(EncoderContext::state_destroyed):
		{
			eWarning("[eEncoder] trying to release inactive encoder %d fd=%d, state=%d", encoder_index, encoderfd, encoder[encoder_index].state);
			return;
		}
		default:
			break;
	}


	if (encoder[encoder_index].backend == EncoderContext::backend_dreamsource)
	{
		EncoderContext &slot = encoder[encoder_index];
		eDebug("[eEncoder][Dreamsource] stopping HDMI-IN encoder fd=%d", encoderfd);
		slot.state = EncoderContext::state_finishing;
		if (slot.encoder_fd >= 0)
		{
			close(slot.encoder_fd);
			slot.encoder_fd = -1;
		}
		slot.kill();
		if (slot.navigation_instance)
			slot.navigation_instance->stopService();
		if (slot.output_fd >= 0)
			close(slot.output_fd);
		if (slot.file_fd >= 0)
			close(slot.file_fd);
		slot.output_fd = slot.file_fd = -1;
		slot.navigation_instance = nullptr;
		slot.state = EncoderContext::state_idle;
		return;
	}

	if(encoder[encoder_index].stream_thread != nullptr)
	{
		encoder[encoder_index].stream_thread->stop();
		delete encoder[encoder_index].stream_thread;
		encoder[encoder_index].stream_thread = nullptr;
	}

	encoder[encoder_index].state = EncoderContext::state_finishing;
	encoder[encoder_index].kill();

	// Send STOP_TRANSCODING ioctl before closing (required for BCM encoders!)
	if(bcm_encoder && encoder[encoder_index].encoder_fd >= 0)
	{
		eDebug("[eEncoder] freeEncoder: sending STOP_TRANSCODING ioctl");
		if(ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_STOP_TRANSCODING, 0))
			eWarning("[eEncoder] freeEncoder: STOP_TRANSCODING ioctl failed");
	}

	encoder[encoder_index].navigation_instance->getCurrentService(service);

	service->tap(tservice);

	if(tservice)
		tservice->stopTapToFD();

	encoder[encoder_index].navigation_instance->stopService();

	close(encoder[encoder_index].encoder_fd);
	close(encoder[encoder_index].file_fd);
	encoder[encoder_index].encoder_fd = -1;
	encoder[encoder_index].file_fd = -1;
	encoder[encoder_index].navigation_instance = nullptr;
	encoder[encoder_index].state = EncoderContext::state_idle;
}

int eEncoder::getUsedEncoderCount()
{
	int count = 0;

	for(int encoder_index = 0; encoder_index < (int)encoder.size(); encoder_index++)
	{
		switch(encoder[encoder_index].state)
		{
			case(EncoderContext::state_running):
			case(EncoderContext::state_wait_pmt):
			{
				count++;
				break;
			}
			default:
				break;
		}
	}

	return(count);
}

void eEncoder::navigation_event(int encoder_index, int event)
{
	eDebug("[eEncoder] navigation event: %d %d", encoder_index, event);

	if((encoder_index < 0) || (encoder_index >= (int)encoder.size()))
		return;

	if(event == eDVBServicePMTHandler::eventTuned)
	{
		eDebug("[eEncoder] navigation event tuned: %d %d", encoder_index, event);

		if(encoder[encoder_index].state == EncoderContext::state_wait_pmt)
		{
			ePtr<iPlayableService> service;
			ePtr<iTapService> tservice;
			ePtr<iServiceInformation> info;
			std::vector<int> pids;

			encoder[encoder_index].navigation_instance->getCurrentService(service);
			service->info(info);

			int vpid = info->getInfo(iServiceInformation::sVideoPID);
			int apid = info->getInfo(iServiceInformation::sAudioPID);
			int pmtpid = info->getInfo(iServiceInformation::sPMTPID);

			if((vpid > 0) && (apid > 0) && (pmtpid > 0))
			{
				eDebug("[eEncoder] info complete, vpid: %d (0x%x), apid: %d (0x%x), pmptpid: %d (0x%x)", vpid, vpid, apid, apid, pmtpid, pmtpid);

				pids.push_back(pmtpid);
				pids.push_back(vpid);
				pids.push_back(apid);

				if(ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_PMTPID_MIPS, pmtpid) ||
						ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_VPID_MIPS, vpid) ||
						ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_APID_MIPS, apid))
				{
					eDebug("[eEncoder] set ioctl(mips) failed");

					if(ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_PMTPID_ARM, pmtpid) ||
							ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_VPID_ARM, vpid) ||
							ioctl(encoder[encoder_index].encoder_fd, IOCTL_BROADCOM_SET_APID_ARM, apid))
					{
						eWarning("[eEncoder] set ioctl(arm) failed too, giving up");
						freeEncoder(encoder[encoder_index].encoder_fd);
						return;
					}
				}

				encoder[encoder_index].run();

				if(encoder[encoder_index].file_fd < 0)
				{
					service->tap(tservice);

					if(tservice == nullptr)
					{
						eWarning("[eEncoder] tap service failed");
						freeEncoder(encoder[encoder_index].encoder_fd);
						return;
					}

					tservice->startTapToFD(encoder[encoder_index].encoder_fd, pids);
				}
				else
				{
					service->stop();

					if(encoder[encoder_index].stream_thread != nullptr)
					{
						eWarning("[eEncoder] datapump already running");
						return;
					}

					encoder[encoder_index].stream_thread = new eDVBRecordStreamThread(188, 188 * 256, true);
					encoder[encoder_index].stream_thread->setTargetFD(encoder[encoder_index].encoder_fd);
					encoder[encoder_index].stream_thread->start(encoder[encoder_index].file_fd);
				}

				encoder[encoder_index].state = EncoderContext::state_running;
			}
		}
	}
}

void eEncoder::navigation_event_0(int event)
{
	navigation_event(0, event);
}

void eEncoder::navigation_event_1(int event)
{
	navigation_event(1, event);
}


void eEncoder::EncoderContext::threadDreamSource(void)
{
	GstElement *pipeline = NULL;
	GstBus *bus = NULL;
	GError *error = NULL;
	GstStateChangeReturn state_result = GST_STATE_CHANGE_FAILURE;
	hasStarted();

	if (output_fd < 0)
	{
		eWarning("[eEncoder][Dreamsource] encoder thread has no output fd");
		return;
	}

	std::string description = dreamsource_pipeline_description(output_fd, bitrate);
	eDebug("[eEncoder][Dreamsource] pipeline: %s", description.c_str());
	pipeline = gst_parse_launch(description.c_str(), &error);
	if (!pipeline || error)
	{
		eWarning("[eEncoder][Dreamsource] pipeline creation failed: %s",
			error ? error->message : "unknown error");
		if (error)
			g_error_free(error);
		goto out;
	}

	bus = gst_element_get_bus(pipeline);
	if (!bus)
	{
		eWarning("[eEncoder][Dreamsource] unable to get GStreamer bus");
		goto out;
	}
	state_result = gst_element_set_state(pipeline, GST_STATE_PLAYING);
	if (state_result == GST_STATE_CHANGE_FAILURE)
	{
		/* Source elements can post their failure details just after set_state() returns. */
		GstMessage *message = gst_bus_timed_pop_filtered(bus, 2 * GST_SECOND,
			(GstMessageType)(GST_MESSAGE_ERROR | GST_MESSAGE_WARNING));
		if (message)
		{
			dreamsource_log_message(message);
			gst_message_unref(message);
			while ((message = gst_bus_pop_filtered(bus, (GstMessageType)(GST_MESSAGE_ERROR | GST_MESSAGE_WARNING))))
			{
				dreamsource_log_message(message);
				gst_message_unref(message);
			}
		}
		else
		{
			eWarning("[eEncoder][Dreamsource] pipeline returned FAILURE without an ERROR/WARNING message on the bus");
			/* Include implicit capsfilters and any parser/mux children created by parse_launch.
			 * These are absent from a fixed list of named elements. */
			GstState pipeline_current = GST_STATE_NULL;
			GstState pipeline_pending = GST_STATE_VOID_PENDING;
			GstStateChangeReturn pipeline_query = gst_element_get_state(pipeline,
				&pipeline_current, &pipeline_pending, 0);
			eWarning("[eEncoder][Dreamsource] pipeline state query result=%d current=%s pending=%s",
				pipeline_query, gst_element_state_get_name(pipeline_current),
				gst_element_state_get_name(pipeline_pending));
			GstIterator *iterator = gst_bin_iterate_recurse(GST_BIN(pipeline));
			if (iterator)
			{
				GValue item = G_VALUE_INIT;
				GstIteratorResult iter_result;
				while ((iter_result = gst_iterator_next(iterator, &item)) == GST_ITERATOR_OK)
				{
					GstElement *element = GST_ELEMENT(g_value_get_object(&item));
					GstState current = GST_STATE_NULL;
					GstState pending = GST_STATE_VOID_PENDING;
					GstStateChangeReturn element_result = gst_element_get_state(element, &current, &pending, 0);
					GstElementFactory *factory = gst_element_get_factory(element);
					const char *factory_name = factory ? gst_plugin_feature_get_name(GST_PLUGIN_FEATURE(factory)) : "unknown";
					eWarning("[eEncoder][Dreamsource] child %s (%s) state result=%d current=%s pending=%s",
						GST_ELEMENT_NAME(element), factory_name, element_result,
						gst_element_state_get_name(current), gst_element_state_get_name(pending));
					g_value_reset(&item);
				}
				if (G_IS_VALUE(&item))
					g_value_unset(&item);
				if (iter_result == GST_ITERATOR_RESYNC)
					gst_iterator_resync(iterator);
				gst_iterator_free(iterator);
			}
		}
		eWarning("[eEncoder][Dreamsource] failed to set pipeline to PLAYING (state result=%d)", state_result);
		goto out;
	}

	if (state_result == GST_STATE_CHANGE_ASYNC)
	{
		GstState current = GST_STATE_NULL;
		GstState pending = GST_STATE_VOID_PENDING;
		state_result = gst_element_get_state(pipeline, &current, &pending, 5 * GST_SECOND);
		eDebug("[eEncoder][Dreamsource] pipeline state after startup: result=%d current=%s pending=%s",
			state_result, gst_element_state_get_name(current), gst_element_state_get_name(pending));
		if (state_result == GST_STATE_CHANGE_FAILURE)
		{
			GstMessage *message = gst_bus_pop_filtered(bus, (GstMessageType)(GST_MESSAGE_ERROR | GST_MESSAGE_WARNING));
			if (message)
			{
				dreamsource_log_message(message);
				gst_message_unref(message);
			}
			eWarning("[eEncoder][Dreamsource] pipeline failed while transitioning to PLAYING");
			goto out;
		}
	}
	else
		eDebug("[eEncoder][Dreamsource] pipeline accepted PLAYING state (result=%d)", state_result);

	while (state == state_running)
	{
		GstMessage *message = gst_bus_timed_pop_filtered(bus, 250 * GST_MSECOND,
			(GstMessageType)(GST_MESSAGE_ERROR | GST_MESSAGE_EOS));
		if (!message)
			continue;
		dreamsource_log_message(message);
		GstMessageType type = GST_MESSAGE_TYPE(message);
		gst_message_unref(message);
		if (type == GST_MESSAGE_ERROR || type == GST_MESSAGE_EOS)
			break;
	}

out:
	if (pipeline)
		gst_element_set_state(pipeline, GST_STATE_NULL);
	if (bus)
		gst_object_unref(bus);
	if (pipeline)
		gst_object_unref(pipeline);
	if (output_fd >= 0)
	{
		close(output_fd);
		output_fd = -1;
	}
	eDebug("[eEncoder][Dreamsource] encoder thread finished");
}

void eEncoder::EncoderContext::thread(void)
{
	if (backend == backend_dreamsource)
	{
		threadDreamSource();
		return;
	}

	hasStarted();

	eDebug("[EncoderContext %x] start ioctl transcoding", (int)pthread_self());

	if(ioctl(encoder_fd, IOCTL_BROADCOM_START_TRANSCODING, 0))
		eWarning("[eEncoder] thread encoder failed");

	eDebug("[EncoderContext %x] finish ioctl transcoding", (int)pthread_self());
}

eAutoInitPtr<eEncoder> init_eEncoder(eAutoInitNumbers::service + 1, "Encoders");
