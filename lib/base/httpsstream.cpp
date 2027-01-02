#include <cstdio>
#include <arpa/inet.h>
#include <cerrno>
#include <string>
#include <vector>

static std::string resolveStreamUrl(const std::string &base, const std::string &location)
{
	std::string target = location;
	while (!target.empty() && (target[0] == ' ' || target[0] == '\t')) target.erase(0, 1);
	while (!target.empty() && (target[target.size() - 1] == ' ' || target[target.size() - 1] == '\t' || target[target.size() - 1] == '\r' || target[target.size() - 1] == '\n')) target.erase(target.size() - 1);
	if (target.empty() || target.compare(0, 7, "http://") == 0 || target.compare(0, 8, "https://") == 0) return target;
	size_t schemeEnd = base.find("://");
	if (schemeEnd == std::string::npos) return target;
	if (target.compare(0, 2, "//") == 0) return base.substr(0, schemeEnd + 1) + target;
	size_t authorityEnd = base.find('/', schemeEnd + 3);
	std::string authority = authorityEnd == std::string::npos ? base : base.substr(0, authorityEnd);
	std::string basePath = authorityEnd == std::string::npos ? "/" : base.substr(authorityEnd);
	size_t suffixPos = basePath.find_first_of("?#");
	if (suffixPos != std::string::npos) basePath.erase(suffixPos);
	if (target[0] == '/') return authority + target;
	if (target[0] == '?' || target[0] == '#') return authority + basePath + target;
	size_t targetSuffix = target.find_first_of("?#");
	std::string suffix = targetSuffix == std::string::npos ? "" : target.substr(targetSuffix);
	if (targetSuffix != std::string::npos) target.erase(targetSuffix);
	size_t slash = basePath.rfind('/');
	std::string combined = (slash == std::string::npos ? "/" : basePath.substr(0, slash + 1)) + target;
	std::vector<std::string> segments;
	size_t pos = 0;
	while (pos < combined.size()) {
		while (pos < combined.size() && combined[pos] == '/') ++pos;
		size_t end = combined.find('/', pos);
		if (end == std::string::npos) end = combined.size();
		std::string segment = combined.substr(pos, end - pos);
		if (segment == "..") { if (!segments.empty()) segments.pop_back(); }
		else if (!segment.empty() && segment != ".") segments.push_back(segment);
		pos = end;
	}
	std::string resolved = authority + "/";
	for (size_t i = 0; i < segments.size(); ++i) { if (i) resolved += "/"; resolved += segments[i]; }
	if (!combined.empty() && combined[combined.size() - 1] == '/' && resolved[resolved.size() - 1] != '/') resolved += "/";
	return resolved + suffix;
}

#include <lib/base/httpsstream.h>
#include <lib/base/eerror.h>
#include <lib/base/wrappers.h>
#include <lib/base/nconfig.h> // access to python config

// for shutdown
#include <sys/socket.h>

DEFINE_REF(eHttpsStream);

eHttpsStream::eHttpsStream()
{
	streamSocket = -1;
	connectionStatus = FAILED;
	isChunked = false;
	currentChunkSize = 0;
	partialPktSz = 0;
	tmpBufSize = 32;
	tmpBuf = (char*)malloc(tmpBufSize);
	if (eConfigManager::getConfigBoolValue("config.usage.remote_fallback_enabled", false))
		startDelay = 500000;
	else
	{
		int delay = eConfigManager::getConfigIntValue("config.usage.http_startdelay");
		startDelay = delay * 1000;
	}

	ctx = NULL;
	ssl = NULL;
}

eHttpsStream::~eHttpsStream()
{
	abort_badly();
	kill();
	free(tmpBuf);
	close();
}

int eHttpsStream::openUrl(const std::string &url, std::string &newurl)
{
	int retval;
	int port;
	std::string hostname;
	std::string uri = url;
	std::string request;
	size_t buflen = 1024;
	char *linebuf = NULL;
	int result;
	long verifyResult = X509_V_OK;
	char proto[100];
	int statuscode = 0;
	int errorCode = -1;
	char statusmsg[100];
	bool playlist = false;
	bool contenttypeparsed = false;
	//std::string PREFERRED_CIPHERS = "HIGH:!aNULL:!kRSA:!PSK:!SRP:!MD5:!RC4";
	std::string PREFERRED_CIPHERS = "ALL:!aNULL:!eNULL";
	const char *errstr = NULL;

	close();
	/* A new response starts with fresh transfer and TS packet state. */
	isChunked = false;
	currentChunkSize = 0;
	partialPktSz = 0;

	std::string user_agent = "HbbTV/1.1.1 (+PVR+RTSP+DL; Sonic; TV44; 1.32.455; 2.002) Bee/3.5";
	std::string extra_headers = "";
	size_t pos = uri.find('#');
	if (pos != std::string::npos)
	{
		extra_headers = uri.substr(pos + 1);
		uri = uri.substr(0, pos);

		pos = extra_headers.find("User-Agent=");
		if (pos != std::string::npos)
		{
			size_t hpos_start = pos + 11;
			size_t hpos_end = extra_headers.find('&', hpos_start);
			if (hpos_end != std::string::npos)
				user_agent = extra_headers.substr(hpos_start, hpos_end - hpos_start);
			else
				user_agent = extra_headers.substr(hpos_start);
		}
	}

	int pathindex = uri.find("/", 8);
	if (pathindex > 0)
	{
		hostname = uri.substr(8, pathindex - 8);
		uri = uri.substr(pathindex, uri.length() - pathindex);
	}
	else
	{
		hostname = uri.substr(8, uri.length() - 8);
		uri = "/";
	}
	int authenticationindex = hostname.find("@");
	if (authenticationindex > 0)
	{
		authorizationData =  base64encode(hostname.substr(0, authenticationindex));
		hostname = hostname.substr(authenticationindex + 1);
	}
	int customportindex = hostname.find(":");
	if (customportindex > 0)
	{
		port = atoi(hostname.substr(customportindex + 1, hostname.length() - customportindex - 1).c_str());
		hostname = hostname.substr(0, customportindex);
	}
	else if (customportindex == 0)
	{
		port = atoi(hostname.substr(1, hostname.length() - 1).c_str());
		hostname = "localhost";
	}
	else
	{
		port = 443;
	}

	ctx = initCTX();
	if (!ctx)
	{
		eDebug("[eHttpsStream] initCTX failed");
		goto error;
	}

	streamSocket = Connect(hostname.c_str(), port, 10);
	if (streamSocket < 0)
	{
		eDebug("[eHttpsStream] Connect failed on %s", hostname.c_str());
		goto error;
	}

	ssl = SSL_new(ctx);		/* create new SSL connection state */
	if (!ssl)
	{
		eDebug("[eHttpsStream] SSL_new failed");
		goto error;
	}

	/* set preffered ciphers */
	if (!SSL_set_cipher_list(ssl, PREFERRED_CIPHERS.c_str()))
	{
		eDebug("[eHttpsStream] SSL_set_cipher_list failed");
		goto error;
	}

	/* initialize TLS SNI extension when enabled */
#ifdef SSL_CTRL_SET_TLSEXT_HOSTNAME
	if (!SSL_set_tlsext_host_name(ssl, hostname.c_str()))
	{
		eDebug("[eHttpsStream] SSL_set_tlsext_host_name failed");
		goto error;
	}
#endif

	/* Verify the requested hostname when peer verification is enabled. */
#if OPENSSL_VERSION_NUMBER >= 0x10002000L
	if (SSL_CTX_get_verify_mode(ctx) & SSL_VERIFY_PEER)
	{
		X509_VERIFY_PARAM *verifyParam = SSL_get0_param(ssl);
		struct in_addr ipv4Address;
		struct in6_addr ipv6Address;
		int hostVerifyConfigured = 0;
		if (verifyParam)
		{
			if (inet_pton(AF_INET, hostname.c_str(), &ipv4Address) == 1 || inet_pton(AF_INET6, hostname.c_str(), &ipv6Address) == 1)
				hostVerifyConfigured = X509_VERIFY_PARAM_set1_ip_asc(verifyParam, hostname.c_str());
			else
				hostVerifyConfigured = X509_VERIFY_PARAM_set1_host(verifyParam, hostname.c_str(), 0);
		}
		if (!hostVerifyConfigured)
		{
			eDebug("[eHttpsStream] Unable to configure certificate hostname verification");
			goto error;
		}
	}
#endif

	/* attach the socket descriptor */
	if (!SSL_set_fd(ssl, streamSocket))
	{
		eDebug("[eHttpsStream] SSL_set_fd failed");
		goto error;
	}

	retval = SSL_connect(ssl);
	if (retval <= 0)
	{
		errstr = ERR_reason_error_string(ERR_get_error());
		eDebug("[eHttpsStream] SSL handshake failed: %s", errstr != NULL ? errstr : "unknown SSL error");
		goto error;
	}

	verifyResult = SSL_get_verify_result(ssl);
	if (verifyResult != X509_V_OK)
	{
		eWarning("[eHttpsStream] Certificate verification Error %ld", verifyResult);
		if (SSL_CTX_get_verify_mode(ctx) & SSL_VERIFY_PEER)
			goto error;
	}

	eDebug("[eHttpsStream] Connected with %s encryption", SSL_get_cipher(ssl));
	showCerts(ssl);

	request = "GET ";
	request.append(uri).append(" HTTP/1.1\r\n");
	request.append("Host: ").append(hostname).append("\r\n");
	request.append("User-Agent: ").append(user_agent).append("\r\n");
	if (authorizationData != "")
	{
		request.append("Authorization: Basic ").append(authorizationData).append("\r\n");
	}

	pos = 0;
	while (pos != std::string::npos && !extra_headers.empty())
	{
		std::string name, value;
		size_t start = pos;
		size_t len = std::string::npos;
		pos = extra_headers.find('=', pos);
		if (pos != std::string::npos)
		{
			len = pos - start;
			pos++;
			name = extra_headers.substr(start, len);
			start = pos;
			len = std::string::npos;
			pos = extra_headers.find('&', pos);
			if (pos != std::string::npos)
			{
				len = pos - start;
				pos++;
			}
			value = extra_headers.substr(start, len);
		}
		if (!name.empty() && !value.empty())
		{
			if (name.compare("User-Agent") == 0)
				continue;
			eDebug("[eHttpsStream] setting extra-header '%s:%s'", name.c_str(), value.c_str());
			request.append(name).append(": ").append(value).append("\r\n");
		}
		else
		{
			eDebug("[eHttpsStream] Invalid header format %s", extra_headers.c_str());
			break;
		}
	}

	request.append("Accept: */*\r\n");
	request.append("Connection: close\r\n");
	request.append("\r\n");

	if (SSL_writeAll(ssl, request.c_str(), request.length()) < 0)
		goto error;

	linebuf = (char*)malloc(buflen);

	result = SSL_readLine(ssl, &linebuf, &buflen);
	if (result <= 0)
		goto error;

	result = sscanf(linebuf, "%99s %d %99s", proto, &statuscode, statusmsg);
	if (result != 3 || (statuscode != 200 && statuscode != 206 && statuscode != 301 && statuscode != 302 && statuscode != 303 && statuscode != 307 && statuscode != 308))
	{
		/* Do not retry permanent client errors. */
		if (result == 3 && statuscode >= 400 && statuscode < 500 && statuscode != 408 && statuscode != 429)
			errorCode = -2;
		eDebug("[eHttpsStream] %s: wrong http response code: %d", __func__, statuscode);
		goto error;
	}

	while (1)
	{
		result = SSL_readLine(ssl, &linebuf, &buflen);
		if (!contenttypeparsed)
		{
			char contenttype[33];
			if (sscanf(linebuf, "Content-Type: %32s", contenttype) == 1)
			{
				contenttypeparsed = true;
				if (!strcasecmp(contenttype, "application/text")
				|| !strcasecmp(contenttype, "audio/x-mpegurl")
				|| !strcasecmp(contenttype, "audio/mpegurl")
				|| !strcasecmp(contenttype, "application/m3u"))
				{
					/* assume we'll get a playlist, some text file containing a stream url */
					playlist = true;
				}
				continue;
			}
		}
		if (playlist && !strncasecmp(linebuf, "https://", 8))
		{
			newurl = linebuf;
			eDebug("[eHttpsStream] %s: playlist entry: %s", __func__, newurl.c_str());
			break;
		}
		if (((statuscode == 301) || (statuscode == 302) || (statuscode == 303) || (statuscode == 307) || (statuscode == 308)) &&
				strncasecmp(linebuf, "location: ", 10) == 0)
		{
			newurl = resolveStreamUrl(url, std::string(&linebuf[10]));
			if (!extra_headers.empty())
				newurl.append("#").append(extra_headers);
			eDebug("[eHttpsStream] %s: redirecting to: %s", __func__, newurl.c_str());
			break;
		}

		if (((statuscode == 200) || (statuscode == 206)) && !strncasecmp(linebuf, "transfer-encoding: chunked", strlen("transfer-encoding: chunked")))
		{
			isChunked = true;
		}
		if (!playlist && result == 0)
			break;
		if (result < 0)
			break;
	}

	free(linebuf);
	return 0;
error:
	eDebug("[eHttpsStream] %s failed", __func__);
	free(linebuf);
	close();
	return errorCode;
}

int eHttpsStream::open(const char *url)
{
	streamUrl = url;
	/*
	 * We're in gui thread context here, and establishing
	 * a connection might block for up to 10 seconds.
	 * Spawn a new thread to establish the connection.
	 */
	connectionStatus = BUSY;
	eDebug("[eHttpsStream] Start thread");
	run();
	return 0;
}

void eHttpsStream::thread()
{
	hasStarted();
	usleep(startDelay); // wait up to half a second
	std::string currenturl, newurl;
	currenturl = streamUrl;
	for (unsigned int i = 0; i < 5; i++)
	{
		int ret = -1;
		/* Retry transient connection failures before giving up. */
		for (int retry = 0; retry < 4; retry++)
		{
			ret = openUrl(currenturl, newurl);
			if (ret >= 0 || ret == -2)
				break;
			if (retry < 3)
			{
				eDebug("[eHttpsStream] connect failed, retry %d", retry + 1);
				usleep(1000000);
			}
		}
		if (ret < 0)
		{
			eDebug("[eHttpsStream] Thread end NO connection");
			connectionStatus = FAILED;
			return;
		}
		if (newurl == "")
		{
			eDebug("[eHttpsStream] Thread end connection");
			connectionStatus = CONNECTED;
			return;
		}
		/* switch to new url */
		close();
		currenturl = newurl;
		newurl = "";
	}
	eDebug("[eHttpsStream] thread end NO connection");
	connectionStatus = FAILED;
	return;
}
int eHttpsStream::close()
{
	int retval = -1;

	if (ssl)
	{
		if (!SSL_shutdown(ssl))	/* try to shutdown up to 2 times */
		{
			if (streamSocket >= 0)
			{
				/* send TCP FIN to force shutdown */
				shutdown(streamSocket, SHUT_WR);
			}
			SSL_shutdown(ssl);
		}
		SSL_free(ssl);			/* release connection state */
		ssl = NULL;
	}

	if (ctx)
	{
		SSL_CTX_free(ctx);		/* release context */
		ctx = NULL;
	}

	if (streamSocket >= 0)
	{
		retval = ::close(streamSocket);
		streamSocket = -1;
	}
	return retval;
}

ssize_t eHttpsStream::syncNextRead(void *buf, ssize_t length)
{
	unsigned char *b = (unsigned char*)buf;
	unsigned char *e = b + length;
	partialPktSz = 0;

	if (*(char*)buf != 0x47)
	{
		// the current read is not aligned
		// get the head position of the last packet
		// so we'll try to align the next read
		/* Scan only bytes inside the buffer; e initially points one past it. */
		e--;
		while (e != b && *e != 0x47) e--;
	}
	else
	{
		// the current read is aligned
		// get the last incomplete packet position
		e -= length % packetSize;
	}

	if (e != b && e != (b + length))
	{
		partialPktSz = (b + length) - e;
		// if the last packet is read partially save it to align the next read
		if (partialPktSz > 0 && partialPktSz < packetSize)
		{
			memcpy(partialPkt, e, partialPktSz);
		}
	}
	return (length - partialPktSz);
}

ssize_t eHttpsStream::httpChunkedRead(void *buf, size_t count)
{
	ssize_t ret = -1;
	size_t total_read = partialPktSz;

	// write partial packet from the previous read
	if (partialPktSz > 0)
	{
		memcpy(buf, partialPkt, partialPktSz);
		partialPktSz = 0;
	}

	if (!isChunked)
	{
		ret = SSL_singleRead(ssl,((char*)buf) + total_read , count - total_read);
		if (ret > 0)
		{
			ret += total_read;
			ret = syncNextRead(buf, ret);
		}
	}
	else
	{
		while (total_read < count)
		{
			if (0 == currentChunkSize)
			{
				do
				{
					ret = SSL_readLine(ssl, &tmpBuf, &tmpBufSize);
					if (ret < 0) return -1;
				} while (!*tmpBuf && ret > 0); /* skip CR LF from last chunk */
				if (ret == 0)
					break;
				/* Reject malformed or negative chunk lengths before converting to size_t. */
				errno = 0;
				char *endptr = NULL;
				long chunkSize = strtol(tmpBuf, &endptr, 16);
				if (endptr == tmpBuf || errno == ERANGE || chunkSize < 0)
					return -1;
				while (*endptr == ' ' || *endptr == '\t') ++endptr;
				if (*endptr && *endptr != ';')
					return -1;
				currentChunkSize = (size_t)chunkSize;
				if (currentChunkSize == 0) return -1;
			}

			size_t to_read = count - total_read;
			if (currentChunkSize < to_read)
				to_read = currentChunkSize;

			// do not wait too long if we have something in the buffer already
			ret = SSL_singleRead(ssl, ((char*)buf) + total_read, to_read);
			if (ret <= 0)
				break;
			currentChunkSize -= ret;
			total_read += ret;
		}
		if (total_read > 0)
		{
			ret = syncNextRead(buf, total_read);
		}
	}
	return ret;
}

ssize_t eHttpsStream::read(off_t offset, void *buf, size_t count)
{
	if (connectionStatus == BUSY)
		return 0;
	else if (connectionStatus == FAILED)
		return -1;
	return httpChunkedRead(buf, count);
}

int eHttpsStream::valid()
{
	if (connectionStatus == BUSY)
		return 0;
	return streamSocket >= 0;
}

off_t eHttpsStream::length()
{
	return (off_t)-1;
}

off_t eHttpsStream::offset()
{
	return 0;
}

SSL_CTX* eHttpsStream::initCTX()
{
	const SSL_METHOD *method;
	SSL_CTX *ctx;

#if (OPENSSL_VERSION_NUMBER >= 0x10100000L)
	if (!OPENSSL_init_ssl(OPENSSL_INIT_SSL_DEFAULT, NULL))
	{
		eDebug("[eHttpsStream] Error initializing OpenSSL");
		return NULL;
	}
#else
	SSL_library_init();
	SSL_load_error_strings();
	OpenSSL_add_all_algorithms();
#endif

	method = SSLv23_method();		/* Create new client-method instance TODO rename to TLS_method */
	if (!method)
	{
		eDebug("[eHttpsStream] Error initializing OpenSSL");
		return NULL;
	}

	ctx = SSL_CTX_new(method);		/* Create new context */
	if (!ctx)
	{
		eDebug("[eHttpsStream] Error initializing OpenSSL");
		return NULL;
	}

#if OPENSSL_VERSION_NUMBER >= 0x10002000L
	/* Enable certificate-chain verification when a system CA store is available. */
	if (SSL_CTX_load_verify_locations(ctx, NULL, "/etc/ssl/certs"))
		SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
	else
		eWarning("[eHttpsStream] CA store unavailable; keeping legacy certificate handling");
#else
	/* Older OpenSSL versions lack portable hostname verification support. */
	if (!SSL_CTX_load_verify_locations(ctx, NULL, "/etc/ssl/certs"))
		eDebug("[eHttpsStream] Error loading trust store");
#endif

	/* TODO Add SSL_CTX_use_certificate_file controller by Enigma2 to allow client certificates */
#if 0
	if (!SSL_CTX_use_certificate_file(ctx, "/etc/enigma2/certificate.pem", SSL_FILETYPE_PEM))
	{
		eDebug("[eHttpsStream] Error loading client certificate");
	}
	SSL_CTX_use_PrivateKey_file(ctx, "/etc/enigma2/key.pem", SSL_FILETYPE_PEM);
#endif

	const long flags = SSL_OP_NO_SSLv2 | SSL_OP_NO_SSLv3 | SSL_OP_NO_COMPRESSION;
	SSL_CTX_set_options(ctx, flags);	/* Allow only TLS */

	return ctx;
}

void eHttpsStream::showCerts(SSL *ssl)
{
	X509 *cert;
	char *line;

	cert = SSL_get_peer_certificate(ssl);	/* get the server's certificate */
	if (cert)
	{
		eDebug("[eHttpsStream] Show Server Sertificates");
		line = X509_NAME_oneline(X509_get_subject_name(cert), 0, 0);
		eDebug("[eHttpsStream] Subject: %s", line);
		free(line); /* free the malloc'ed string */
		line = X509_NAME_oneline(X509_get_issuer_name(cert), 0, 0);
		eDebug("[eHttpsStream] Issuer: %s", line);
		free(line); /* free the malloc'ed string */
		X509_free(cert); /* free the malloc'ed certificate copy */
	}
	else
	{
		eWarning("[eHttpsStream] No certificates!");
	}
}

ssize_t eHttpsStream::SSL_writeAll(SSL *ssl, const void *buf, size_t count)
{
	int retval;
	char *ptr = (char*)buf;
	size_t handledcount = 0;
	while (handledcount < count)
	{
		retval = SSL_write(ssl, &ptr[handledcount], count - handledcount);

		if (retval == 0) return -1;
		if (retval < 0)
		{
			if (errno == EINTR) continue;
			eDebug("[eHttpsStream] SSL_writeAll error: %m");
			return retval;
		}
		handledcount += retval;
	}
	return handledcount;
}

ssize_t eHttpsStream::SSL_singleRead(SSL *ssl, void *buf, size_t count)
{
	int retval;
	while (1)
	{
		retval = SSL_read(ssl, buf, count);
		if (retval < 0)
		{
			if (errno == EINTR) continue;
			eDebug("[eHttpsStream] singleRead error: %m");
		}
		return retval;
	}
}

ssize_t eHttpsStream::SSL_readLine(SSL *ssl, char** buffer, size_t* bufsize)
{
	size_t i = 0;
	int result;
	while (1)
	{
		if (i >= *bufsize)
		{
			char *newbuf = (char*)realloc(*buffer, (*bufsize)+1024);
			if (newbuf == NULL)
				return -ENOMEM;
			*buffer = newbuf;
			*bufsize = (*bufsize) + 1024;
		}
		result = SSL_singleRead(ssl, (*buffer) + i, 1);
		if (result <= 0 || (*buffer)[i] == '\n')
		{
			(*buffer)[i] = '\0';
			return result <= 0 ? -1 : i;
		}
		if ((*buffer)[i] != '\r') i++;
	}
	return -1;
}
