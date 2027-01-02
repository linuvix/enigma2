#include <lib/base/ebase.h>
#include <lib/base/eerror.h>
#include <lib/base/init_num.h>
#include <lib/base/init.h>
#include <lib/base/nconfig.h>
#include <lib/base/object.h>
#include <lib/dvb/decoder.h>
#include <lib/dvb/encoder.h>
#include <lib/service/servicehdmi.h>
#include <lib/service/service.h>

#include <string>
#include <unistd.h>

#ifdef HAVE_HDMIIN_DM
#include <fcntl.h>
#include <string.h>

static const char *proc_hdmi_rx_monitor = "/proc/stb/hdmi-rx/0/hdmi_rx_monitor";
static const char *proc_hdmi_rx_monitor_audio = "/proc/stb/audio/hdmi_rx_monitor";
static unsigned int dm_hdmiin_users = 0;

static void dm_hdmiin_write(const char *path, const char *value)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0)
	{
		eWarning("[eServiceHDMI] cannot open %s: %m", path);
		return;
	}
	if (write(fd, value, strlen(value)) < 0)
		eWarning("[eServiceHDMI] cannot write %s: %m", path);
	close(fd);
}
#endif

eServiceFactoryHDMI::eServiceFactoryHDMI()
{
	ePtr<eServiceCenter> sc;

	eServiceCenter::getPrivInstance(sc);
	if (sc)
	{
		std::list<std::string> extensions;
		sc->addServiceFactory(eServiceFactoryHDMI::id, this, extensions);
	}

	m_service_info = new eStaticServiceHDMIInfo();
}

eServiceFactoryHDMI::~eServiceFactoryHDMI()
{
	ePtr<eServiceCenter> sc;

	eServiceCenter::getPrivInstance(sc);
	if (sc)
	{
		sc->removeServiceFactory(eServiceFactoryHDMI::id);
	}
}

DEFINE_REF(eServiceFactoryHDMI)

RESULT eServiceFactoryHDMI::play(const eServiceReference &ref, ePtr<iPlayableService> &ptr)
{
	ptr = new eServiceHDMI(ref);
	return 0;
}

RESULT eServiceFactoryHDMI::record(const eServiceReference &ref, ePtr<iRecordableService> &ptr)
{
	ptr = new eServiceHDMIRecord(ref);
	return 0;
}

RESULT eServiceFactoryHDMI::list(const eServiceReference &, ePtr<iListableService> &ptr)
{
	ptr = nullptr;
	return -1;
}

RESULT eServiceFactoryHDMI::info(const eServiceReference &ref, ePtr<iStaticServiceInformation> &ptr)
{
	ptr = m_service_info;
	return 0;
}

RESULT eServiceFactoryHDMI::offlineOperations(const eServiceReference &, ePtr<iServiceOfflineOperations> &ptr)
{
	ptr = nullptr;
	return -1;
}

DEFINE_REF(eStaticServiceHDMIInfo)

eStaticServiceHDMIInfo::eStaticServiceHDMIInfo()
{
}

RESULT eStaticServiceHDMIInfo::getName(const eServiceReference &ref, std::string &name)
{
	if (ref.name.length())
	{
		name = ref.name;
	}
	else
	{
		name = "HDMI IN";
	}
	return 0;
}

int eStaticServiceHDMIInfo::getLength(const eServiceReference &ref)
{
	return -1;
}

int eStaticServiceHDMIInfo::getInfo(const eServiceReference &ref, int w)
{
	return iServiceInformation::resNA;
}

long long eStaticServiceHDMIInfo::getFileSize(const eServiceReference &ref)
{
	return 0;
}

eServiceHDMI::eServiceHDMI(eServiceReference ref)
 : m_ref(ref), m_decoder_index(0), m_noaudio(false)
#ifdef HAVE_HDMIIN_DM
 , m_hdmiin_active(false)
#endif
{

}

eServiceHDMI::~eServiceHDMI()
{
#ifdef HAVE_HDMIIN_DM
	/*
	 * Navigation normally calls stop() before releasing a service. Also
	 * release the HDMI receiver here: some shutdown/replacement paths drop
	 * the last service reference without a matching stop(), which would
	 * otherwise leave the receiver monitor enabled until reboot.
	 */
	if (m_hdmiin_active)
	{
		m_hdmiin_active = false;
		if (dm_hdmiin_users > 0 && --dm_hdmiin_users == 0)
		{
			dm_hdmiin_write(proc_hdmi_rx_monitor_audio, "off");
			dm_hdmiin_write(proc_hdmi_rx_monitor, "off");
		}
	}
#endif
}

DEFINE_REF(eServiceHDMI);

RESULT eServiceHDMI::connectEvent(const sigc::slot<void(iPlayableService*,int)> &event, ePtr<eConnection> &connection)
{
	connection = new eConnection((iPlayableService*)this, m_event.connect(event));
	return 0;
}

RESULT eServiceHDMI::start()
{
#ifdef HAVE_HDMIIN_DM
	/*
	 * Use the same controls as the Dreambox HDMI-IN menu action.
	 * Recording creates a second navigation instance for the encoder,
	 * so keep HDMI-IN active until the last HDMI service instance stops.
	 */
	if (!m_hdmiin_active)
	{
		if (dm_hdmiin_users == 0)
		{
			dm_hdmiin_write(proc_hdmi_rx_monitor_audio, "on");
			dm_hdmiin_write(proc_hdmi_rx_monitor, "on");
		}
		++dm_hdmiin_users;
		m_hdmiin_active = true;
	}
#else
	m_decoder = new eTSMPEGDecoder(NULL, m_decoder_index);
	m_decoder->setVideoPID(1, 0);
	if (!m_noaudio)
		m_decoder->setAudioPID(1, 0);
	m_decoder->play();
#endif
	m_event(this, evStart);
	return 0;
}

RESULT eServiceHDMI::stop()
{
#ifdef HAVE_HDMIIN_DM
	if (m_hdmiin_active)
	{
		m_hdmiin_active = false;
		if (dm_hdmiin_users > 0 && --dm_hdmiin_users == 0)
		{
			dm_hdmiin_write(proc_hdmi_rx_monitor_audio, "off");
			dm_hdmiin_write(proc_hdmi_rx_monitor, "off");
		}
	}
#else
	m_decoder = NULL;
#endif
	m_event(this, evStopped);
	return 0;
}

RESULT eServiceHDMI::setTarget(int target, bool noaudio = false)
{
	m_decoder_index = target;
	m_noaudio = noaudio;
	return 0;
}

RESULT eServiceHDMI::info(ePtr<iServiceInformation> &i)
{
	i = this;
	return 0;
}

RESULT eServiceHDMI::getName(std::string &name)
{
	if (m_ref.name.length())
	{
		name = m_ref.name;
	}
	else
	{
		name = "HDMI IN";
	}
	return 0;
}

int eServiceHDMI::getInfo(int w)
{
	return resNA;
}

std::string eServiceHDMI::getInfoString(int w)
{
	return "";
}

ePtr<iServiceInfoContainer> eServiceHDMI::getInfoObject(int w)
{
	return NULL;
}

DEFINE_REF(eServiceHDMIRecord);

eServiceHDMIRecord::eServiceHDMIRecord(const eServiceReference &ref)
{
	m_simulate = false;
	m_ref = ref;
	m_state = stateIdle;
	m_target_fd = -1;
	m_error = 0;
	m_encoder_fd = -1;
	m_buffersize = -1;
	m_thread = NULL;
}

RESULT eServiceHDMIRecord::prepare(const char *filename, time_t begTime, time_t endTime, int eit_event_id, const char *name, const char *descr, const char *tags, bool descramble, bool recordecm, int packetsize)
{
	m_filename = filename;

	if (m_state == stateIdle)
	{
		return doPrepare();
	}
	return -1;
}

RESULT eServiceHDMIRecord::prepareStreaming(bool descramble, bool includeecm)
{
	return -1;
}

RESULT eServiceHDMIRecord::start(bool simulate)
{
	m_simulate = simulate;
	m_event((iRecordableService*)this, evStart);
	return doRecord();
}

RESULT eServiceHDMIRecord::stop()
{
	if (!m_simulate)
		eDebug("[eServiceHDMIRecord] stop recording!");
	if (m_state == stateRecording)
	{
		if (m_thread)
		{
			m_thread->stop();
			m_thread->stopSaveMetaInformation();
		}
		if (m_target_fd >= 0)
		{
			::close(m_target_fd);
			m_target_fd = -1;
		}

		m_state = statePrepared;
	} else if (!m_simulate)
		eDebug("[eServiceHDMIRecord] (was not recording)");
	if (m_state == statePrepared)
	{
		m_thread = NULL;
		if (!m_simulate && m_encoder_fd >= 0 && eEncoder::getInstance())
			eEncoder::getInstance()->freeEncoder(m_encoder_fd);
		m_encoder_fd = -1;
		m_state = stateIdle;
	}
	m_event((iRecordableService*)this, evRecordStopped);
	return 0;
}

int eServiceHDMIRecord::doPrepare()
{
	/*
	 * Do not start the HDMI encoder during prepare(). Enigma2 may prepare a
	 * recording well before it actually starts; starting the live GStreamer
	 * pipeline here can fill its pipe before the recorder has a reader.
	 * Allocate the encoder in doRecord(), immediately before starting the
	 * recording thread.
	 */
	m_state = statePrepared;
	return 0;
}

int eServiceHDMIRecord::doRecord()
{
	int err = doPrepare();
	if (err)
	{
		m_error = errTuneFailed;
		m_event((iRecordableService*)this, evRecordFailed);
		return err;
	}

	if (!m_thread && !m_simulate)
	{
		eDebug("[eServiceHDMIRecord] Recording to %s...", m_filename.c_str());
		::remove(m_filename.c_str());
		int fd = ::open(m_filename.c_str(), O_WRONLY | O_CREAT | O_LARGEFILE | O_CLOEXEC, 0666);
		if (fd < 0)
		{
			eDebug("[eServiceHDMIRecord] can't open recording file: %m");
			m_error = errOpenRecordFile;
			m_event((iRecordableService*)this, evRecordFailed);
			return errOpenRecordFile;
		}

		m_target_fd = fd;
		if (m_encoder_fd < 0)
		{
			if (eEncoder::getInstance())
				m_encoder_fd = eEncoder::getInstance()->allocateHDMIEncoder(m_ref.toString(), m_buffersize);
			if (m_encoder_fd < 0)
			{
				eWarning("[eServiceHDMIRecord] unable to allocate HDMI-IN encoder");
				::close(m_target_fd);
				m_target_fd = -1;
				m_error = errTuneFailed;
				m_event((iRecordableService*)this, evRecordFailed);
				return -1;
			}
		}

		m_thread = new eDVBRecordFileThread(188, 20, m_buffersize);
		m_thread->setTargetFD(fd);
	}

	eDebug("[eServiceHDMIRecord] start recording...");

	if (m_state != stateRecording)
	{
		if (m_thread && m_encoder_fd >= 0)
		{
			m_thread->startSaveMetaInformation(m_filename);
			m_thread->start(m_encoder_fd);
		}
		m_state = stateRecording;
	}

	m_error = 0;
	m_event((iRecordableService*)this, evRecordRunning);
	return 0;
}

RESULT eServiceHDMIRecord::stream(ePtr<iStreamableService> &ptr)
{
	ptr = NULL;
	return -1;
}

RESULT eServiceHDMIRecord::subServices(ePtr<iSubserviceList> &ptr)
{
	ptr = NULL;
	return -1;
}

RESULT eServiceHDMIRecord::frontendInfo(ePtr<iFrontendInformation> &ptr)
{
	ptr = this;
	return 0;
}

RESULT eServiceHDMIRecord::connectEvent(const sigc::slot<void(iRecordableService*,int)> &event, ePtr<eConnection> &connection)
{
	connection = new eConnection((iRecordableService*)this, m_event.connect(event));
	return 0;
}

eAutoInitPtr<eServiceFactoryHDMI> init_eServiceFactoryHDMI(eAutoInitNumbers::service + 1, "eServiceFactoryHDMI");
