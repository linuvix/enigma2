# -*- coding: utf-8 -*-
# PYTHON IMPORTS
import subprocess
from datetime import datetime, timezone, timedelta
from json import loads
from html.parser import HTMLParser
from os.path import exists
from twisted.internet.reactor import callInThread, callFromThread
from ssl import create_default_context, _create_unverified_context as SkipCertificateVerification
from urllib.parse import unquote, urlencode
from urllib.request import build_opener, HTTPDigestAuthHandler, HTTPHandler, HTTPSHandler, HTTPPasswordMgrWithDefaultRealm, Request
from time import time
from pathlib import Path
from xml.etree.ElementTree import XML, ParseError
from ipaddress import ip_address
from socket import getaddrinfo, gaierror, gethostname

# ENIGMA IMPORTS
from enigma import eTimer
from skin import parameters
from Components.ActionMap import HelpableActionMap
from Components.config import config
from Components.ScrollLabel import ScrollLabel
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Components.About import GetIPsFromNetworkInterfaces
from Components.SystemInfo import BoxInfo
from Components.Pixmap import Pixmap
from Screens.MessageBox import MessageBox
from Screens.ChoiceBox import ChoiceBox
from Screens.Screen import Screen
from Screens.Setup import Setup
from Tools.BoundFunction import boundFunction
from Tools.Directories import fileExists, resolveFilename, SCOPE_CURRENT_SKIN

# GLOBALS
MODULE_NAME = __name__.split(".")[-1]


def isLoopback(host):
	if host == "localhost":
		return True
	try:
		return ip_address(host).is_loopback
	except ValueError:
		return False


def isLocalHost(host):
	if isLoopback(host):
		return True
	if host.lower() == gethostname().lower():
		return True
	try:
		targetIPs = {info[4][0] for info in getaddrinfo(host, None)}
	except gaierror:
		return False
	localIPs = {"127.0.0.1", "::1"}
	try:
		localIPs |= {ip for _, ip in GetIPsFromNetworkInterfaces()}
	except OSError:
		pass
	return bool(targetIPs & localIPs)


def camDisplayName(text):
	return "NCam" if "ncam" in (text or "").lower() else "OSCam"


def safeInt(value, default=0):
	try:
		return int(value)
	except (TypeError, ValueError, OverflowError):
		return default


class OSCamGlobals():
	def __init__(self):
		pass

	def getBGColor(self, index):
		colors = self.bgColors or (0x10fcfce1, 0x10f1f6e6, 0x10e2e0ef)
		return colors[index % len(colors)]

	def openWebIF(self, part="status", label="", fmt="json", log=False, params=None):
		udata = self.getUserData()
		if isinstance(udata, str):
			return False, None, None, None, udata.encode()
		proto, ip, port, user, pwd, api, signstatus = udata
		webifok, url, result = self.callApi(proto=proto, ip=ip, port=port,
						username=user, password=pwd, api=api,
						fmt=fmt, part=part, label=label, log=log, params=params)
		return webifok, api, url, signstatus, result

	def parseWebIFJSON(self, result, tag="oscam"):
		if not result:
			return None
		try:
			response = loads(result)
		except (ValueError, UnicodeError, RecursionError, TypeError) as error:
			print(f"[{MODULE_NAME}] Invalid WebIF JSON response: {error}")
			return None
		data = response.get(tag) if isinstance(response, dict) else None
		if not isinstance(data, dict):
			return None
		status = data.get("status", {})
		if not isinstance(status, dict) or not isinstance(data.get("sysinfo", {}), dict):
			return None
		clients = status.get("client", [])
		entitlements = data.get("entitlements", [])
		if not isinstance(clients, list) or not all(isinstance(entry, dict) for entry in clients):
			return None
		if not isinstance(entitlements, list) or not all(isinstance(entry, dict) for entry in entitlements):
			return None
		# Normalise optional nested fields because OSCam/NCam versions differ.
		for client in clients:
			for key in ("connection", "request", "times"):
				if not isinstance(client.get(key), dict):
					client[key] = {}
			connection = client["connection"]
			if not isinstance(connection.get("entitlements", []), list):
				connection["entitlements"] = []
			connection["entitlements"] = [entry for entry in connection["entitlements"] if isinstance(entry, dict)]
			if not isinstance(client.get("protocol", ""), str):
				client["protocol"] = str(client.get("protocol") or "")
		return data

	def confPath(self):
		cam, api = "ncam", "api"
		webif = ipv6compiled = False
		port = signstatus = data = error = conffile = url = verfile = None
		cam = cam if fileExists("/tmp/.ncam/ncam.version") else "oscam"
		verfilename = f"{cam}.version"
		api = f"{cam}{api}"
		if config.oscaminfo.userDataFromConf.value:  # Find and parse running oscam, ncam (auto)
			verfile = f"/tmp/.{verfilename.split('.')[0]}/{verfilename}"
			if exists(verfile):
				try:
					data = Path(verfile).read_text()
				except (OSError, UnicodeError) as error:
					data = None
					print(f"[{MODULE_NAME}] Unable to read {verfile}: {error}")
		else:  # Find and parse running oscam, ncam (api)
			webifok, url, result = self.callApi(proto="https" if config.oscaminfo.usessl.value else "http",
												ip=str(config.oscaminfo.ip.value),
												port=str(config.oscaminfo.port.value),
												username=str(config.oscaminfo.username.value),
												password=str(config.oscaminfo.password.value),
												api=api, fmt="html", part="files", label=verfilename)
			result = result.decode("UTF-8", "ignore") if isinstance(result, bytes) else str(result or "")
			if webifok:
				try:
					xml = XML(result).find("file")
					data = xml.text.strip() if xml is not None and xml.text else None
				except (ParseError, TypeError, ValueError):
					data = None
			else:
				error = result

		if data:
			self.confPath.__func__._content = data
			for i in self.confPath.__func__._content.splitlines():
				if "web interface support:" in i.lower():
					webif = {"no": False, "yes": True}.get(i.split(":")[1].strip(), False)
				elif "webifport:" in i.lower():
					port = i.split(":")[1].strip()
					if port == "0":
						port = None
				elif "configdir:" in i.lower():
					conffile = f"{i.split(':')[1].strip()}{verfilename.replace('version', 'conf')}"
				elif "ipv6 support:" in i.lower():
					ipv6compiled = {"no": False, "yes": True}.get(i.split(":")[1].strip())
				elif "signature:" in i.lower():
					signstatus = i.split(":")[1].strip()
				elif "subject:" in i.lower():
					signstatus = f"{i.split(':')[1].strip()} ({signstatus})"
				else:
					continue
		else:
			error = f"unexpected result from {(verfile or '')}{(url or '')}" if not error else error
		return webif, port, api, ipv6compiled, signstatus, conffile, error

	def getUserData(self):
		ret = _("No system softcam configured!")
		if fileExists("/tmp/.ncam/ncam.version") or fileExists("/tmp/.oscam/oscam.version"):
			webif, port, api, ipv6compiled, signstatus, conffile, error = self.confPath()
			ip, proto, blocked = "127.0.0.1", "http", False
			user = pwd = None
			conffile = f"{conffile or 'oscam.conf'}"
			ret = _("%s webif disabled") % camDisplayName(api) if not error else error
			if webif and port is not None:
				if config.oscaminfo.userDataFromConf.value:
					if conffile is not None and exists(conffile):
						try:
							with open(conffile, encoding="UTF-8", errors="replace") as data:
								for line in data:
									if "=" not in line or line.lstrip().startswith("#"):
										continue
									key, value = (part.strip() for part in line.split("=", 1))
									key = key.lower()
									if key == "httpuser":
										user = value
									elif key == "httppwd":
										pwd = value
									elif key == "httpport":
										port = value
										if port.startswith("+"):
											proto, port = "https", port[1:]
									elif key == "httpallowed":
										blocked = True
										allowed = value
										if any(address in allowed for address in ("::1", "127.0.0.1", "0.0.0.0-255.255.255.255")):
											blocked = False
											ip = "::1" if "::1" in allowed and ipv6compiled else "127.0.0.1"
						except (OSError, UnicodeError) as error:
							print(f"[{MODULE_NAME}] Unable to read {conffile}: {error}")
							blocked = True
				else:
					proto = "https" if config.oscaminfo.usessl.value else "http"
					ip = str(config.oscaminfo.ip.value)
					port = str(config.oscaminfo.port.value)
					user = str(config.oscaminfo.username.value)
					pwd = str(config.oscaminfo.password.value)
				if not blocked:
					ret = proto, ip, port, user, pwd, api, signstatus
		return ret

	def callApi(self, proto="http", ip="127.0.0.1", port="83", username=None, password=None, api="oscamapi", fmt="json", part="status", label="", log=False, params=None):
		url = None
		webhandler = HTTPHandler if proto == "http" else HTTPSHandler(context=(create_default_context() if config.oscaminfo.verifycert.value else SkipCertificateVerification()))
		if part == "status":
			style, appendix = ("html", "&appendlog=1") if log else (fmt, "")
			url = f"{proto}://{ip}:{port}/{api}.{style}?part=status{appendix}"
		elif part in ("userstats", "userconfig"):
			query = {"part": part}
			if params:
				query.update(params)
			url = f"{proto}://{ip}:{port}/{api}.html?{urlencode(query)}"
		elif part in ("readers", "readerlist"):
			# OSCam/NCam expose reader XML through the API part=readerlist.
			query = {"part": "readerlist"}
			if params:
				query.update(params)
			url = f"{proto}://{ip}:{port}/{api}.html?{urlencode(query)}"
		elif part == "readerconfig":
			url = f"{proto}://{ip}:{port}/readerconfig.html?{urlencode({'label': label})}"
		elif part == "serverfile":
			url = f"{proto}://{ip}:{port}/files.html?{urlencode({'file': label})}"
		elif part in ["restart", "shutdown"]:
			url = f"{proto}://{ip}:{port}/shutdown.html?action={part}"
		elif label:
			key = "file" if part == "files" else "label"
			url = f"{proto}://{ip}:{port}/{api}.{fmt}?{urlencode({'part': part, key: label})}"
		if not url:
			return False, None, _("Unsupported WebIF request: %s" % part).encode("UTF-8")
		opener = build_opener(webhandler)
		if username and password and url:
			pwman = HTTPPasswordMgrWithDefaultRealm()
			pwman.add_password(None, url, username, password)
			authhandler = HTTPDigestAuthHandler(pwman)
			opener = build_opener(webhandler, authhandler)
		try:
			cache_buster = f"&_t={int(time() * 1000)}" if "?" in url else f"?_t={int(time() * 1000)}"
			request = Request(url + cache_buster)
			request.add_header("Cache-Control", "no-cache, no-store, must-revalidate")
			request.add_header("Pragma", "no-cache")
			request.add_header("Expires", "0")
			data = opener.open(request, timeout=5).read()
			return True, url, data
		except (OSError, UnicodeError) as error:
			if hasattr(error, "reason"):
				errmsg = str(error.reason)
			elif hasattr(error, "errno"):
				errmsg = str(error.errno)
			else:
				errmsg = str(error)
			print(f"[{MODULE_NAME}] ERROR in module 'callApi': Unexpected error accessing WebIF: {errmsg}")
			return False, url, errmsg.encode("UTF-8", "ignore")

	def parseTimestamp(self, value):
		if not value:
			return None
		try:
			return datetime.fromisoformat(value)
		except ValueError:
			try:
				return datetime.strptime(value, "%d.%m.%YT%H:%M:%S%z")
			except ValueError:
				return None

	def getCapabilities(self):
		if hasattr(self.confPath.__func__, "_content") and self.confPath.__func__._content:
			content = self.confPath.__func__._content
			idx = content.lower().find("web interface support")
			if idx != -1:
				section = content[idx:]
				return True, section
		return False, "<no capabilities found>"

	def updateLog(self):
		webifok, api, url, signstatus, result = self.openWebIF(log=True)
		ret, result = False, result.decode("UTF-8", "ignore")
		if webifok:
			try:
				xml = XML(result).find("log")
				ret, result = True, xml.text.strip() if xml is not None else "<no log found>"
			except ParseError:
				pass
		return ret, result


class OSCamInfo(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamInfo" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OScam Information" flags="wfNoBorder" resolution="1920,1080">
			<widget name="logo" position="15,15" size="80,80" zPosition="5" alphatest="blend"/>
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1710,15" size="210,90" font="Regular;75" noWrap="1" halign="center" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Default</convert>
			</widget>
			<widget source="global.CurrentTime" render="Label" position="1470,15" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Format:%A</convert>
			</widget>
			<widget source="global.CurrentTime" render="Label" position="1470,51" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Format:%e. %B</convert>
			</widget>
			<widget source="buildinfos" render="Label" position="360,64" size="1200,40" font="Regular;30" halign="center" valign="center" foregroundColor="#092CBDF" backgroundColor="#10101010"/>
			<widget source="extrainfos" render="Label" position="15,102" size="1905,32" font="Regular;26" halign="center" valign="center" foregroundColor="#092CBDF" backgroundColor="#10101010"/>
			<widget source="timerinfos" render="Label" position="15,136" size="1905,34" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010"/>
			<eLabel text="#" position="15,172" size="23,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Reader/User" position="40,172" size="173,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="AU" position="215,172" size="88,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Address" position="305,172" size="168,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Port" position="475,172" size="88,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Protocol" position="565,172" size="223,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="srvid:caid@provid" position="790,172" size="268,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Last Channel" position="1060,172" size="233,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="LB Value/Reader" position="1295,172" size="233,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Online\nIdle" position="1530,172" size="163,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Status" position="1695,172" size="210,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<widget source="outlist" render="Listbox" position="15,210" size="1890,600" backgroundColor="#10b3b3b3" enableWrapAround="1" scrollbarMode="showOnDemand" >
				<convert type="TemplatedMultiContent">
					{"template": [  # index 0 is backgroundcolor
					MultiContentEntryText(pos=(0,0), size=(23,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=1),  # type
					MultiContentEntryText(pos=(25,0), size=(173,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=2),  # Reader/User
					MultiContentEntryText(pos=(200,0), size=(88,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=3),  # AU
					MultiContentEntryText(pos=(290,0), size=(168,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=4),  # Adress
					MultiContentEntryText(pos=(460,0), size=(88,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=5),  # Port
					MultiContentEntryText(pos=(550,0), size=(223,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=6),  # Protocol
					MultiContentEntryText(pos=(775,0), size=(268,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=7),  # srvid:caid@provid
					MultiContentEntryText(pos=(1045,0), size=(233,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=8),  # Last Channel
					MultiContentEntryText(pos=(1280,0), size=(233,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=9),  # LB Value/Reader
					MultiContentEntryText(pos=(1515,0), size=(163,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=10),  # Online+Idle
					MultiContentEntryText(pos=(1680,0), size=(210,75), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=11)  # Status
					], "fonts": [gFont("Regular",27)], "itemHeight":75
					}
				</convert>
			</widget>
			<widget name="logtext" position="15,812" size="1890,150" font="Regular;24" halign="left" valign="top" padding="10,0,10,0" foregroundColor="#00000000" backgroundColor="#10ECEAF6" noWrap="0" scrollbarMode="showNever" />
			<eLabel text="System Ram" position="15,964" size="171,42" font="Regular;27" halign="center" valign="center" foregroundColor="#FFFF30" backgroundColor="#105a5a5a" />
			<widget source="total" render="Label" position="188,964" size="228,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="used" render="Label" position="418,964" size="228,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="free" render="Label" position="648,964" size="228,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="buffer" render="Label" position="878,964" size="228,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="camname" render="Label" position="1108,964" size="125,42" font="Regular;27" valign="center" halign="center" foregroundColor="#FFFF30" backgroundColor="#105a5a5a" />
			<widget source="virtuell" render="Label" position="1235,964" size="338,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="resident" render="Label" position="1575,964" size="330,42" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel name="red" position="20,1010" size="10,65" backgroundColor="#00ff0000" zPosition="1" />
			<eLabel name="green" position="320,1010" size="10,65" backgroundColor="#0000ff00" zPosition="1" />
			<eLabel name="yellow" position="620,1010" size="10,65" backgroundColor="#00ffff00" zPosition="1" />
			<eLabel name="blue" position="920,1010" size="10,65" backgroundColor="#000000ff" zPosition="1" />
			<widget source="key_red" render="Label" position="40,1020" size="380,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_green" render="Label" position="340,1020" size="380,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_yellow" render="Label" position="640,1020" size="380,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_blue" render="Label" position="940,1020" size="380,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_OK" render="Label" position="1185,1020" size="60,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_entitlements" render="Label" position="1260,1020" size="250,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_menu" render="Label" position="1530,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
			<widget source="key_exit" render="Label" position="1730,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.skinName = "OSCamInfo"
		webifok, api, url, signstatus, result = self.openWebIF()
		self.camName = camDisplayName(api)
		self.setTitle(_("%sInfo: Information") % self.camName)
		self.rulist = []
		self.lastWebifOk = False
		self.isLocal = False
		self._isLocalKey = None
		self._fetchInProgress = False
		self._failCount = 0
		self.actionsClosed = False
		self["logo"] = Pixmap()
		self["buildinfos"] = StaticText()
		self["extrainfos"] = StaticText()
		self["timerinfos"] = StaticText()
		self["outlist"] = List([])
		self["logtext"] = ScrollLabel(_("<no log found>"))
		self["total"] = StaticText()
		self["used"] = StaticText()
		self["free"] = StaticText()
		self["buffer"] = StaticText()
		self["camname"] = StaticText()
		self["virtuell"] = StaticText()
		self["resident"] = StaticText()
		self["key_red"] = StaticText(_("Shutdown %s") % self.camName)
		self["key_green"] = StaticText(_("Restart %s") % self.camName)
		self["key_yellow"] = StaticText(_("Show Capabilities"))
		self["key_blue"] = StaticText(_("Show Log"))
		self["key_OK"] = StaticText()
		self["key_entitlements"] = StaticText()
		self["key_menu"] = StaticText(_("Menu"))
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions", "MenuActions"], {
			"ok": (self.keyOk, _("Show details")),
			"cancel": (self.exit, _("Close the screen")),
			"menu": (self.keyMenu, _("Open Settings")),
			"red": (self.keyShutdown, _("Shutdown %s") % self.camName),
			"green": (self.keyRestart, _("Restart %s") % self.camName),
			"yellow": (self.keyInfo, _("Open Capability")),
			"blue": (self.keyBlue, _("Open Log"))
			}, prio=1, description=_("%sInfo Actions") % self.camName)
		self.loop = eTimer()
		self.loop.callback.append(self._triggerDataUpdate)
		self.actionRefreshTimer = eTimer()
		self.actionRefreshTimer.callback.append(self._triggerDataUpdate)
		self.onLayoutFinish.append(self.onLayoutFinished)
		self.bgColors = parameters.get("OSCamInfoBGcolors", (0x10fcfce1, 0x10f1f6e6, 0x10e2e0ef))

	def onLayoutFinished(self):
		if fileExists("/tmp/.ncam/ncam.version"):
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/NcamLogo.png")
		else:
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/OscamLogo.png")
		self["logo"].instance.setPixmapFromFile(Logo)
		self.showHideKeyOk()
		self["outlist"].onSelectionChanged.append(self.showHideKeyOk)
		if config.oscaminfo.userDataFromConf.value:
			callInThread(self._checkConfPath)
		else:
			self._triggerDataUpdate()
			if config.oscaminfo.autoUpdate.value:
				self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def _checkConfPath(self):
		confPathResult = self.confPath()[0]
		callFromThread(self._onConfPathChecked, confPathResult)

	def _onConfPathChecked(self, confPathResult):
		if getattr(self, "actionsClosed", True):
			return
		if not confPathResult:
			config.oscaminfo.userDataFromConf.value = False
			config.oscaminfo.userDataFromConf.save()
		self._triggerDataUpdate()
		if config.oscaminfo.autoUpdate.value:
			self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def _triggerDataUpdate(self):
		if getattr(self, "actionsClosed", True):
			return
		callInThread(self._fetchOScamData)

	def _updateIsLocal(self):
		key = (bool(config.oscaminfo.userDataFromConf.value), str(config.oscaminfo.ip.value))
		if key != self._isLocalKey:
			self._isLocalKey = key
			self.isLocal = key[0] or isLocalHost(key[1])

	def _fetchOScamData(self):
		if getattr(self, "actionsClosed", True) or self._fetchInProgress:
			return
		self._fetchInProgress = True
		try:
			self._updateIsLocal()
			try:
				webifok, api, url, signstatus, result = self.openWebIF()
			except Exception as error:
				webifok, api, url, signstatus = False, None, _("WebIF"), None
				result = str(error).encode("UTF-8", "ignore")
			self.lastWebifOk = webifok
			if webifok:
				self._failCount = 0
			else:
				self._failCount += 1
				if self._failCount >= 5:
					self.loop.stop()
					print(f"[{MODULE_NAME}] WebIF unreachable 5 times, stopping auto-update")
			callFromThread(self._updateMainUI, webifok, api, url, signstatus, result)
			callFromThread(self.updateKeyLabels)
		finally:
			self._fetchInProgress = False

	def updateKeyLabels(self):
		# Screen.doClose clears instance attributes before a pending fetch may finish.
		if getattr(self, "actionsClosed", True):
			return
		self["key_red"].setText(_("Shutdown %s") % self.camName if self.lastWebifOk else "")
		if self.lastWebifOk:
			self["key_green"].setText(_("Restart %s") % self.camName)
		elif self.isLocal:
			self["key_green"].setText(_("Start %s") % self.camName)
		else:
			self["key_green"].setText("")

	def _updateMainUI(self, webifok, api, url, signstatus, result):
		if getattr(self, "actionsClosed", True):
			return
		ctime = datetime.fromisoformat(datetime.now(timezone.utc).astimezone().isoformat())
		currtime = "Protocol Time: %s - %s" % (ctime.strftime("%x"), ctime.strftime("%X"))
		na = _("n/a")
		tag, camname = {"oscamapi": ("oscam", "OSCam"), "ncamapi": ("ncam", "NCam"), None: (na, na)}.get(api)
		if camname != na:
			self.camName = camname
		if webifok:
			json = self.parseWebIFJSON(result, tag)
			if json is None:
				self["extrainfos"].setText(_("Invalid JSON response from WebIF. Status information may be out of date."))
				return
			sysinfo = json.get("sysinfo", {})
			stime_iso = json.get("starttime", None)
			stime_dt = self.parseTimestamp(stime_iso)
			starttime = "Start Time: %s - %s" % (stime_dt.strftime("%x"), stime_dt.strftime("%X")) if stime_dt else na
			runtime = "%s Run Time: %s" % (camname, json.get("runtime", na))
			version = "%s: %s" % (camname, json.get("version", na))
			srvidfile = "srvidfile: %s" % json.get("srvidfile", na)
			url = "%s: %s//%s" % (_("Host"), url.split('/')[0], url.split('/')[2])
			signed = "%s: %s" % (_("Signed by"), signstatus) if signstatus else ""
			rulist = []
			outlist = []
			detailslist = []
			for client in json.get("status", {}).get("client", []):
				connection = client.get("connection", {})
				request = client.get("request", {})
				times = client.get("times", {})
				currtype = str(client.get("type") or "")
				encodeduser = client.get("rname_enc", "") if currtype in ("p", "r") else client.get("name_enc", "")
				readeruser = unquote(str({"s": "root", "h": "root"}.get(currtype, encodeduser or na)))
				au = {"-1": "ON", "0": "OFF", "1": "ACTIVE"}.get(str(client.get("au", na)), na)
				ip = connection.get("ip", "")
				port = connection.get("port", na)
				protocol = "\n".join(str(client.get("protocol") or "").split(" "))
				srinfo = "%s:%s@%s" % (request.get("srvid", na), request.get("caid", na), request.get("provid", na))
				chinfo = "%s\n%s" % (request.get("chname", na), request.get("chprovider", na))
				answered = request.get("answered", "")
				ecmtime = request.get("ecmtime", na)
				lbvaluereader = "%s (%s ms)" % (answered, ecmtime) if answered and ecmtime else request.get("lbvalue", na)
				login_iso = times.get("login")
				login_dt = self.parseTimestamp(login_iso)
				loginfmt = login_dt.strftime("%X").replace(" days", "d").replace(" day", "d") if login_dt else na
				idle_iso = times.get("idle")
				try:
					idle_delta = timedelta(seconds=float(idle_iso)) if idle_iso not in (None, "") else None
				except (TypeError, ValueError, OverflowError):
					idle_delta = None
				loginfmt += "\n%s" % (self.strf_delta(idle_delta) if idle_delta is not None else na)
				status = str(connection.get("status", na) or na)
				totentitlements = safeInt(connection.get("totentitlements", 0))
				entitlements = connection.get("entitlements", [])
				locentitlements = 0
				for entitlement in entitlements:
					locentitlements = max(locentitlements, safeInt(entitlement.get("locals", 0)))
				maxentitlements = locentitlements
				for entitlement in entitlements:
					for element in ("cccount", "ccchop1", "ccchop2", "ccchopx", "ccccurr", "cccres0", "cccres1", "cccresx", "cccreshare"):
						maxentitlements = max(maxentitlements, safeInt(entitlement.get(element, 0)))
				rulist.append((currtype, readeruser, totentitlements or maxentitlements))
				if currtype in ["p", "r"]:
					status += "\n(%s entitlements)" % totentitlements if totentitlements else "\n(%s of %s cards)" % (locentitlements, maxentitlements)
				coloridx = {"p": 0, "r": 0, "c": 1, "s": 2, "h": 2}.get(currtype, 0)
				bgcolor = self.getBGColor(coloridx)
				outlist.append((bgcolor, currtype, readeruser, au, ip, port, protocol, srinfo, chinfo, lbvaluereader, loginfmt, status))
				detailslist.append((currtype, client))
			order = {"s": 0, "h": 1, "p": 2, "r": 3, "c": 4, "a": 5}
			outlist.sort(key=lambda val: order.get(val[1], 99))
			detailslist.sort(key=lambda val: order.get(val[0], 99))
			rulist.sort(key=lambda val: order.get(val[0], 99))
			self.clientDetails = [item[1] for item in detailslist]
			self.rulist = rulist
			self["buildinfos"].setText("%s | %s | %s" % (version, srvidfile, url))
			self["extrainfos"].setText("%s" % signed)
			self["timerinfos"].setText("%s | %s | %s" % (currtime, starttime, runtime))
			self["total"].setText("Total: %s" % sysinfo.get("mem_cur_total", na))
			self["used"].setText("Used: %s" % sysinfo.get("mem_cur_used", na))
			self["free"].setText("Free: %s" % sysinfo.get("mem_cur_free", na))
			self["buffer"].setText("Buffer: %s" % sysinfo.get("mem_cur_buff", na))
			self["camname"].setText("%s" % camname)
			self["virtuell"].setText("Virtual: %s" % sysinfo.get("%s_vmsize" % tag, na))
			self["resident"].setText("Resident: %s" % sysinfo.get("%s_rsssize" % tag, na))
			self["outlist"].list = outlist
			self.displayLog()
		else:
			self["buildinfos"].setText(url)
			errtext = result.decode("UTF-8", "ignore")
			if self.isLocal:
				self["extrainfos"].setText(_("%s is currently stopped or unreachable. Press GREEN to start it.") % self.camName)
			else:
				self["extrainfos"].setText(_("Unexpected error accessing WebIF: %s") % errtext)
			self["timerinfos"].setText(currtime)

	def strf_delta(self, td):
		if not isinstance(td, timedelta):
			return _("n/a")
		h, r = divmod(int(td.total_seconds()), 60 * 60)
		m, s = divmod(r, 60)
		h, m, s = (str(x).zfill(2) for x in (h, m, s))
		return f"{h}:{m}:{s}"

	def displayLog(self):
		def fetchLog():
			logok, result = self.updateLog()
			callFromThread(self._updateLogUI, logok, result)
		callInThread(fetchLog)

	def _updateLogUI(self, logok, result):
		if getattr(self, "actionsClosed", True):
			return
		if logok:
			self["logtext"].setText(result)
			self["logtext"].moveBottom()
		else:
			self["extrainfos"].setText(_("Unexpected error accessing WebIF: %s") % result)

	def showHideKeyOk(self):
		idx = self["outlist"].getSelectedIndex()
		if idx is not None and self.rulist and 0 <= idx < len(self.rulist) and self.rulist[idx][2] > 0 and self.rulist[idx][0] in ["p", "r"]:
			self["key_OK"].setText(_("OK"))
			self["key_entitlements"].setText(_("Entitlements"))
		else:
			self["key_OK"].setText("")
			self["key_entitlements"].setText("")

	def menuCallback(self):
		self._triggerDataUpdate()
		self.keyCallback()

	def keyCallback(self):
		if config.oscaminfo.autoUpdate.value:
			self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def keyOk(self):
		idx = self["outlist"].getSelectedIndex()
		if idx is None:
			return
		if self.rulist and 0 <= idx < len(self.rulist) and self.rulist[idx][0] in ("p", "r") and self.rulist[idx][2] > 0:
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamEntitlements, self.rulist[idx][1])
		elif getattr(self, "clientDetails", None) and 0 <= idx < len(self.clientDetails):
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamClientDetails, self.clientDetails[idx])

	def keyMenu(self):
		self.session.openWithCallback(self.menuChoice, ChoiceBox, title=_("%sInfo") % self.camName, list=[(_("Readers"), "readers"), (_("Clients"), "clients"), (_("Server information"), "server"), (_("Log"), "log"), (_("Settings"), "setup")])

	def menuChoice(self, choice):
		if not choice:
			return
		if choice[1] == "readers":
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamReaders)
		elif choice[1] == "clients":
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamClients)
		elif choice[1] == "server":
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamServerInfo)
		elif choice[1] == "log":
			self.loop.stop()
			self.session.openWithCallback(self.keyCallback, OSCamInfoLog)
		else:
			self.session.openWithCallback(self.menuCallback, OSCamInfoSetup)

	def keyShutdown(self):
		if not self.lastWebifOk:
			return
		if self.isLocal:
			msg = _("Do you really want to stop %s?") % self.camName
		else:
			msg = _("Do you really want to shut down %s?\n\nATTENTION: To reactivate %s, a complete receiver restart must be carried out!") % (self.camName, self.camName)
		self.session.openWithCallback(boundFunction(self.msgboxCB, "shutdown"), MessageBox, msg, MessageBox.TYPE_YESNO, timeout=10, default=False)

	def keyRestart(self):
		if not self.lastWebifOk and not self.isLocal:
			return
		if not self.lastWebifOk:
			self.session.openWithCallback(boundFunction(self.msgboxCB, "start"), MessageBox, _("%s is currently not running.\n\nDo you want to start it?") % self.camName, MessageBox.TYPE_YESNO, timeout=10, default=True)
		else:
			self.session.openWithCallback(boundFunction(self.msgboxCB, "restart"), MessageBox, _("Do you really want to restart %s?") % self.camName, MessageBox.TYPE_YESNO, timeout=10, default=False)

	def keyInfo(self):
		self.loop.stop()
		self.session.openWithCallback(self.keyCallback, OSCamInfoCapability)

	def keyBlue(self):
		self.loop.stop()
		self.session.openWithCallback(self.keyCallback, OSCamInfoLog)

	def _afterAction(self, action, exitCode=None):
		# Screen.doClose clears instance attributes before a pending action may finish.
		if getattr(self, "actionsClosed", True):
			return
		if exitCode:
			messages = {
				"start": _("Starting %s failed (exit code %s)"),
				"stop": _("Stopping %s failed (exit code %s)"),
				"restart": _("Restarting %s failed (exit code %s)"),
			}
			self._showActionError(messages.get(action, _("%s action failed (exit code %s)")) % (self.camName, exitCode))
		self.actionRefreshTimer.start(3000, True)
		self.updateKeyLabels()
		if config.oscaminfo.autoUpdate.value:
			self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def _localAction(self, action):
		def runAction():
			cmds = {
				"start": ["/etc/init.d/softcam", "start"],
				"stop": ["/etc/init.d/softcam", "stop"],
				"restart": ["/etc/init.d/softcam", "restart"],
			}
			try:
				proc = subprocess.Popen(cmds[action], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
				_, stderr = proc.communicate(timeout=30)
				exitCode = proc.returncode
				if exitCode != 0 and stderr:
					print(f"[{MODULE_NAME}] softcam {action} returned {exitCode}: {stderr.decode('UTF-8', 'ignore')}")
			except Exception as err:
				print(f"[{MODULE_NAME}] ERROR in '_localAction' ({action}): {err}")
				exitCode = 1
			callFromThread(self._afterAction, action, exitCode)
		callInThread(runAction)

	def _remoteAction(self, action):
		def doAction():
			webifok, api, url, signstatus, result = self.openWebIF(part=action)
			if not webifok:
				message = result.decode("UTF-8", "ignore") if isinstance(result, bytes) else str(result)
				callFromThread(self._showActionError, message)
				return
			callFromThread(self._afterAction, action)
		callInThread(doAction)

	def msgboxCB(self, action, answer):
		if answer:
			self.loop.stop()
			localAction = {"shutdown": "stop", "restart": "restart", "start": "start"}[action]
			if self.isLocal:
				self._localAction(localAction)
			else:
				self._remoteAction(action)

	def _showActionError(self, result):
		if getattr(self, "actionsClosed", True):
			return
		print("[%s] ERROR in module 'msgboxCB': %s" % (MODULE_NAME, "Unexpected error accessing WebIF: %s" % result))
		self.session.open(MessageBox, _("Unexpected error accessing WebIF: %s") % result, MessageBox.TYPE_ERROR, timeout=3, close_on_any_key=True)

	def exit(self):
		self.actionsClosed = True
		self.loop.stop()
		self.actionRefreshTimer.stop()
		self.close()



class OSCamReaders(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamReaders" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCam Readers" flags="wfNoBorder" resolution="1920,1080">
			<widget name="logo" position="15,15" size="80,80" zPosition="5" alphatest="blend"/>
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1710,15" size="210,90" font="Regular;75" noWrap="1" halign="center" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Default</convert></widget>
			<widget source="global.CurrentTime" render="Label" position="1470,15" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Format:%A</convert></widget>
			<widget source="global.CurrentTime" render="Label" position="1470,51" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Format:%e. %B</convert></widget>
			<widget source="buildinfos" render="Label" position="360,64" size="1200,40" font="Regular;30" halign="center" valign="center" foregroundColor="#092CBDF" backgroundColor="#10101010"/>
			<widget source="extrainfos" render="Label" position="15,112" size="1905,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010"/>
			<eLabel text="#" position="15,172" size="50,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Reader" position="70,172" size="650,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Protocol" position="725,172" size="500,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Type" position="1230,172" size="300,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="State" position="1535,172" size="370,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<widget source="readerlist" render="Listbox" position="15,210" size="1890,760" font="Regular;30" itemHeight="52" backgroundColor="#10b3b3b3" enableWrapAround="1" scrollbarMode="showOnDemand"><convert type="StringList" /></widget>
			<eLabel name="red" position="20,1010" size="10,65" backgroundColor="#00ff0000" zPosition="1" />
			<eLabel name="green" position="470,1010" size="10,65" backgroundColor="#0000ff00" zPosition="1" />
			<eLabel name="blue" position="920,1010" size="10,65" backgroundColor="#000000ff" zPosition="1" />
			<eLabel name="yellow" position="1370,1010" size="10,65" backgroundColor="#00ffff00" zPosition="1" />
			<widget source="key_red" render="Label" position="40,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_green" render="Label" position="490,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_blue" render="Label" position="940,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_yellow" render="Label" position="1390,1020" size="300,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_exit" render="Label" position="1730,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_("Readers"))
		self.closed = False
		self.readOnly = True
		self.readerRows = []
		self["logo"] = Pixmap()
		self["buildinfos"] = StaticText(_("Loading reader information..."))
		self["extrainfos"] = StaticText("")
		self["readerlist"] = List([])
		self["readerlist"].onSelectionChanged.append(self.updateButtons)
		self["key_red"] = StaticText("")
		self["key_green"] = StaticText("")
		self["key_blue"] = StaticText(_("Refresh"))
		self["key_yellow"] = StaticText(_("Statistics"))
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions"], {
			"up": (self.keyUp, _("Select previous reader")),
			"down": (self.keyDown, _("Select next reader")),
			"red": (self.disableReader, _("Disable selected reader")),
			"green": (self.enableReader, _("Enable selected reader")),
			"blue": (self.refreshReaders, _("Refresh reader list")),
			"yellow": (self.showReaderStats, _("Show selected reader statistics")),
			"cancel": (self.exit, _("Close the screen")),
			"ok": (self.showReaderDetails, _("Show selected reader configuration"))
			}, prio=1, description=_("OSCam/NCam Reader Actions"))
		self.onLayoutFinish.append(self.onLayoutFinished)

	def onLayoutFinished(self):
		logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/NcamLogo.png" if fileExists("/tmp/.ncam/ncam.version") else "icons/OscamLogo.png")
		self["logo"].instance.setPixmapFromFile(logo)
		self.refreshReaders()

	def _parseReaders(self, result):
		try:
			root = XML(result)
		except (ParseError, TypeError, ValueError):
			return True, [], _("Invalid XML response from WebIF")
		readonlyValue = root.get("readonly")
		readonly = readonlyValue is None or str(readonlyValue) not in ("0", "")
		readersNode = root if root.tag == "readers" else root.find(".//readers")
		if readersNode is None:
			return readonly, [], _("The WebIF did not return a readers list")
		rows = []
		for reader in readersNode.findall("reader"):
			label = str(reader.get("label") or "")
			if not label:
				continue
			rows.append({
				"label": label,
				"protocol": str(reader.get("protocol") or _("Unknown")),
				"type": str(reader.get("type") or ""),
				"enabled": str(reader.get("enabled", "0"))
			})
		return readonly, rows, None

	def refreshReaders(self):
		if getattr(self, "closed", True):
			return
		self["buildinfos"].setText(_("Loading reader information..."))
		def fetch():
			ok, api, url, signstatus, result = self.openWebIF(part="readers", fmt="html")
			if ok:
				readonly, rows, error = self._parseReaders(result)
			else:
				readonly, rows, error = True, [], result.decode("UTF-8", "ignore")
			callFromThread(self._setReaders, api, readonly, rows, error)
		callInThread(fetch)

	def _setReaders(self, api, readonly, rows, error=None):
		if getattr(self, "closed", True):
			return
		camName = camDisplayName(api)
		self.setTitle(_("%sInfo: Readers") % camName)
		self["buildinfos"].setText(_("%s | Reader management") % camName)
		self.readOnly = readonly
		self.readerRows = rows
		if rows:
			items = []
			for index, row in enumerate(rows, 1):
				state = _("Enabled") if row["enabled"] == "1" else _("Disabled")
				items.append("%s     %s     %s     %s" % (str(index).rjust(3), row["label"], row["protocol"], "%s - %s" % (row["type"], state)))
			self["readerlist"].setList(items)
			self["extrainfos"].setText(_("%d readers found%s") % (len(rows), _(" (WebIF read-only)") if readonly else ""))
		elif error:
			self["readerlist"].setList([_("Reader list unavailable")])
			self["extrainfos"].setText(str(error))
		else:
			self["readerlist"].setList([_("No readers found")])
			self["extrainfos"].setText(_("The WebIF returned an empty reader list"))
		self.updateButtons()

	def updateButtons(self):
		if self.readOnly or not self.readerRows:
			self["key_red"].setText("")
			self["key_green"].setText("")
			return
		idx = self["readerlist"].getIndex()
		if idx < 0 or idx >= len(self.readerRows):
			self["key_red"].setText("")
			self["key_green"].setText("")
			return
		enabled = self.readerRows[idx]["enabled"] == "1"
		self["key_red"].setText(_("Disable reader") if enabled else "")
		self["key_green"].setText("" if enabled else _("Enable reader"))

	def keyUp(self):
		self["readerlist"].selectPrevious()
		self.updateButtons()

	def keyDown(self):
		self["readerlist"].selectNext()
		self.updateButtons()

	def disableReader(self):
		self._changeReaderState("disable")

	def enableReader(self):
		self._changeReaderState("enable")

	def _changeReaderState(self, action):
		if self.readOnly or not self.readerRows:
			return
		idx = self["readerlist"].getIndex()
		if idx < 0 or idx >= len(self.readerRows):
			return
		row = self.readerRows[idx]
		if (action == "enable") == (row["enabled"] == "1"):
			return
		label = row["label"]

		def sendAction():
			ok, api, url, signstatus, result = self.openWebIF(
				part="readerlist", fmt="html", params={"action": action, "label": label})
			if ok:
				ok, api, url, signstatus, result = self.openWebIF(part="readers", fmt="html")
			if ok:
				readonly, rows, error = self._parseReaders(result)
			else:
				readonly, rows, error = True, [], result.decode("UTF-8", "ignore")
			callFromThread(self._setReaders, api, readonly, rows, error)
		callInThread(sendAction)

	def showReaderStats(self):
		if self.closed or not self.readerRows:
			return
		idx = self["readerlist"].getIndex()
		if idx < 0 or idx >= len(self.readerRows):
			return
		self.session.open(OSCamReaderStats, self.readerRows[idx]["label"])

	def showReaderDetails(self):
		if self.closed or not self.readerRows:
			return
		idx = self["readerlist"].getIndex()
		if idx < 0 or idx >= len(self.readerRows):
			return
		self.session.openWithCallback(self.readerDetailsClosed, OSCamReaderDetails, self.readerRows[idx]["label"])

	def readerDetailsClosed(self, *args):
		if not getattr(self, "closed", True):
			self.refreshReaders()

	def exit(self):
		self.closed = True
		self.close()




class OSCamClients(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamClients" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCam Clients" flags="wfNoBorder" resolution="1920,1080">
			<widget name="logo" position="15,15" size="80,80" zPosition="5" alphatest="blend"/>
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1710,15" size="210,90" font="Regular;75" noWrap="1" halign="center" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Default</convert></widget>
			<widget source="global.CurrentTime" render="Label" position="1470,15" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Format:%A</convert></widget>
			<widget source="global.CurrentTime" render="Label" position="1470,51" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1"><convert type="ClockToText">Format:%e. %B</convert></widget>
			<widget source="buildinfos" render="Label" position="360,64" size="1200,40" font="Regular;30" halign="center" valign="center" foregroundColor="#092CBDF" backgroundColor="#10101010"/>
			<widget source="extrainfos" render="Label" position="15,112" size="1905,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010"/>
			<eLabel text="#" position="15,172" size="50,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Client" position="70,172" size="500,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="IP Address" position="575,172" size="350,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Status" position="930,172" size="400,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Protocol" position="1335,172" size="420,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<eLabel text="Duration" position="1760,172" size="145,36" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a" />
			<widget source="clientlist" render="Listbox" position="15,210" size="1890,700" backgroundColor="#10b3b3b3" enableWrapAround="1" scrollbarMode="showOnDemand">
				<convert type="StringList" />
			</widget>
			<widget source="timerinfos" render="Label" position="15,920" size="1890,55" font="Regular;27" halign="center" valign="center" foregroundColor="white" backgroundColor="#105a5a5a"/>
			<eLabel name="red" position="20,1010" size="10,65" backgroundColor="#00ff0000" zPosition="1" />
			<eLabel name="green" position="470,1010" size="10,65" backgroundColor="#0000ff00" zPosition="1" />
			<eLabel name="blue" position="920,1010" size="10,65" backgroundColor="#000000ff" zPosition="1" />
			<eLabel name="yellow" position="1370,1010" size="10,65" backgroundColor="#00ffff00" zPosition="1" />
			<widget source="key_red" render="Label" position="40,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_green" render="Label" position="490,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_blue" render="Label" position="940,1020" size="410,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_yellow" render="Label" position="1390,1020" size="300,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_exit" render="Label" position="1730,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.closed = False
		self.readOnly = True
		self.clientRows = []
		self["logo"] = Pixmap()
		self["buildinfos"] = StaticText(_("Loading client information..."))
		self["extrainfos"] = StaticText("")
		self["timerinfos"] = StaticText("")
		self["clientlist"] = List([])
		self["key_red"] = StaticText("")
		self["key_green"] = StaticText("")
		self["key_blue"] = StaticText(_("Refresh"))
		self["key_yellow"] = StaticText(_("Statistics"))
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions"], {
			"up": (self.keyUp, _("Select previous client")),
			"down": (self.keyDown, _("Select next client")),
			"red": (self.disableClient, _("Disable selected client")),
			"green": (self.enableClient, _("Enable selected client")),
			"blue": (self.refreshClients, _("Refresh client list")),
			"yellow": (self.showClientStats, _("Show client statistics")),
			"ok": (self.showClientConfig, _("Show client configuration")),
			"cancel": (self.exit, _("Close the screen"))
			}, prio=1, description=_("OSCam/NCam Client Actions"))
		self["clientlist"].onSelectionChanged.append(self.updateButtons)
		self.onLayoutFinish.append(self.onLayoutFinished)

	def onLayoutFinished(self):
		logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/NcamLogo.png" if fileExists("/tmp/.ncam/ncam.version") else "icons/OscamLogo.png")
		self["logo"].instance.setPixmapFromFile(logo)
		self.refreshClients()

	def _parseClients(self, result):
		try:
			root = XML(result)
		except (ParseError, TypeError, ValueError):
			return True, [], _("Invalid XML response from WebIF")
		readonlyValue = root.get("readonly")
		readonly = readonlyValue is None or str(readonlyValue) not in ("0", "")
		usersNode = root if root.tag == "users" else root.find(".//users")
		if usersNode is None:
			return readonly, [], _("The WebIF did not return a clients list")
		rows = []
		for user in usersNode.findall("user"):
			name = str(user.get("name") or "")
			if not name:
				continue
			status = str(user.get("status") or _("Unknown"))
			ip = str(user.get("ip") or _("n/a"))
			protocol = str(user.get("protocol") or _("n/a"))
			duration = ""
			stats = user.find("stats")
			if stats is not None:
				node = stats.find("timeonchannel")
				if node is not None and node.text:
					duration = node.text.strip()
			statsLines = []
			if stats is not None:
				for child in list(stats):
					value = (child.text or "").strip()
					if value:
						statsLines.append("%s: %s" % (child.tag.replace("_", " ").capitalize(), value))
					for key, value in sorted(child.attrib.items()):
						statsLines.append("%s %s: %s" % (child.tag.capitalize(), key.replace("_", " "), value))
			rows.append({"name": name, "status": status, "ip": ip, "protocol": protocol, "duration": duration, "stats": statsLines})
		return readonly, rows, None

	def refreshClients(self):
		if self.closed:
			return
		self["buildinfos"].setText(_("Loading client information..."))
		def fetch():
			ok, api, url, signstatus, result = self.openWebIF(part="userstats", fmt="xml")
			if ok:
				readonly, rows, error = self._parseClients(result)
			else:
				readonly, rows, error = True, [], result.decode("UTF-8", "ignore")
			callFromThread(self._setClients, api, readonly, rows, error)
		callInThread(fetch)

	def _setClients(self, api, readonly, rows, error=None):
		if self.closed:
			return
		camName = camDisplayName(api)
		self.setTitle(_("%sInfo: Clients") % camName)
		self["buildinfos"].setText(_("%s | Client management") % camName)
		self.readOnly = readonly
		self.clientRows = rows
		if rows:
			items = []
			for index, row in enumerate(rows, 1):
				items.append("%s     %-32s     %-24s     %-28s     %-24s     %s" % (str(index).rjust(3), row["name"][:32], row["ip"][:24], row["status"][:28], row["protocol"][:24], row["duration"] or _("n/a")))
			self["clientlist"].setList(items)
			active = sum(1 for row in rows if "disabled" not in row["status"].lower())
			self["extrainfos"].setText(_("%d clients found | %d enabled%s") % (len(rows), active, _(" | WebIF read-only") if readonly else ""))
			self["timerinfos"].setText(_("Duration shows the current channel time when reported by the WebIF."))
		elif error:
			self["clientlist"].setList([_("Client list unavailable")])
			self["extrainfos"].setText(str(error))
			self["timerinfos"].setText("")
		else:
			self["clientlist"].setList([_("No clients found")])
			self["extrainfos"].setText(_("The WebIF returned an empty client list"))
			self["timerinfos"].setText("")
		self.updateButtons()

	def updateButtons(self):
		if self.readOnly or not self.clientRows:
			self["key_red"].setText("")
			self["key_green"].setText("")
			return
		idx = self["clientlist"].getIndex()
		if idx < 0 or idx >= len(self.clientRows):
			self["key_red"].setText("")
			self["key_green"].setText("")
			return
		disabled = "disabled" in self.clientRows[idx]["status"].lower()
		self["key_red"].setText(_("Disable client") if not disabled else "")
		self["key_green"].setText(_("Enable client") if disabled else "")

	def keyUp(self):
		self["clientlist"].selectPrevious()
		self.updateButtons()

	def keyDown(self):
		self["clientlist"].selectNext()
		self.updateButtons()

	def disableClient(self):
		self._changeClientState(True)

	def enableClient(self):
		self._changeClientState(False)

	def _changeClientState(self, disabled):
		if self.readOnly or not self.clientRows:
			return
		idx = self["clientlist"].getIndex()
		if idx < 0 or idx >= len(self.clientRows):
			return
		row = self.clientRows[idx]
		if ("disabled" in row["status"].lower()) == disabled:
			return
		params = {"user": row["name"], "disabled": "1" if disabled else "0", "action": "Save"}
		def sendAction():
			ok, api, url, signstatus, result = self.openWebIF(part="userconfig", fmt="html", params=params)
			if not ok:
				callFromThread(self._setClients, api, True, [], result.decode("UTF-8", "ignore"))
				return
			ok, api, url, signstatus, result = self.openWebIF(part="userstats", fmt="xml")
			if ok:
				readonly, rows, error = self._parseClients(result)
			else:
				readonly, rows, error = True, [], result.decode("UTF-8", "ignore")
			callFromThread(self._setClients, api, readonly, rows, error)
		callInThread(sendAction)

	def showClientStats(self):
		if self.closed or not self.clientRows:
			return
		idx = self["clientlist"].getIndex()
		if 0 <= idx < len(self.clientRows):
			self.session.open(OSCamClientStats, self.clientRows[idx])

	def showClientConfig(self):
		if self.closed or not self.clientRows:
			return
		idx = self["clientlist"].getIndex()
		if 0 <= idx < len(self.clientRows):
			self.session.open(OSCamClientConfig, self.clientRows[idx]["name"])

	def exit(self):
		self.closed = True
		self.close()


class OSCamClientStats(Screen):
	skin = """
		<screen name="OSCamClientStats" position="0,0" size="1920,1080" backgroundColor="#10101010" title="Client Statistics" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="30,15" size="1860,60" font="Regular;38" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget name="stattext" position="30,85" size="1860,960" font="Regular;25" halign="left" valign="top" padding="24,16,24,16" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" />
		</screen>
		"""

	def __init__(self, session, client):
		Screen.__init__(self, session)
		self["stattext"] = ScrollLabel("")
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.close, _("Close")), "cancel": (self.close, _("Close")),
			"pageUp": (self.keyPageUp, _("Page up")), "up": (self.keyPageUp, _("Page up")),
			"pageDown": (self.keyPageDown, _("Page down")), "down": (self.keyPageDown, _("Page down"))
			}, prio=1, description=_("Client statistics"))
		name = client.get("name") or _("Unknown")
		lines = [_("Client: %s") % name, _("Status: %s") % client.get("status", _("n/a")),
			_("IP address: %s") % client.get("ip", _("n/a")), _("Protocol: %s") % client.get("protocol", _("n/a")),
			_("Channel duration: %s") % (client.get("duration") or _("n/a")), "", _("WebIF statistics"), "-" * 70]
		lines.extend(client.get("stats") or [_("No client statistics were supplied by the WebIF.")])
		self.setTitle(_("Client statistics: %s") % name)
		self["stattext"].setText("\n".join(lines))
		self["stattext"].moveTop()

	def keyPageDown(self):
		self["stattext"].pageDown()

	def keyPageUp(self):
		self["stattext"].pageUp()


class OSCamClientConfig(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamClientConfig" position="0,0" size="1920,1080" backgroundColor="#10101010" title="Client Configuration" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="30,15" size="1860,60" font="Regular;38" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget name="detailtext" position="30,85" size="1860,960" font="Regular;24" halign="left" valign="top" padding="24,16,24,16" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" />
		</screen>
		"""

	def __init__(self, session, username):
		Screen.__init__(self, session)
		self.username = username
		self.closed = False
		self["detailtext"] = ScrollLabel(_("Loading client configuration..."))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.exit, _("Close")), "cancel": (self.exit, _("Close")),
			"pageUp": (self.keyPageUp, _("Page up")), "up": (self.keyPageUp, _("Page up")),
			"pageDown": (self.keyPageDown, _("Page down")), "down": (self.keyPageDown, _("Page down"))
			}, prio=1, description=_("Client configuration"))
		callInThread(self.fetchConfig)

	def fetchConfig(self):
		filename = "ncam.user" if fileExists("/tmp/.ncam/ncam.version") else "oscam.user"
		ok, api, url, signstatus, result = self.openWebIF(part="serverfile", fmt="html", label=filename)
		if ok:
			try:
				parser = OSCamReaderConfigParser()
				parser.feed(result.decode("UTF-8", "replace") if isinstance(result, bytes) else str(result))
				text = parser.getText().strip()
			except Exception as error:
				text = _("Could not parse client configuration: %s") % error
			# Find the matching account section if the WebIF returns the file.
			sections, current = [], []
			for line in text.splitlines():
				if line.strip().startswith("[") and current:
					sections.append(current)
					current = []
				current.append(line)
			if current:
				sections.append(current)
			matched = next((block for block in sections if "[account]" in "\n".join(block).lower() and any(line.partition("=")[0].strip().lower() == "user" and line.partition("=")[2].strip() == self.username for line in block if "=" in line)), None)
			if matched:
				text = "\n".join(matched)
			else:
				text = _("Could not safely identify this account in the WebIF configuration. The complete user file was not displayed.")
			redacted = []
			for line in text.splitlines():
				key, sep, value = line.partition("=")
				if sep and any(word in key.strip().lower() for word in ("password", "passwd", "pwd", "aeskey", "boxkey", "deskey", "secret", "user", "key")):
					line = "%s= %s" % (key, _("(hidden)"))
				redacted.append(line)
			text = "\n".join(redacted) or _("Empty client configuration.")
		else:
			message = result.decode("UTF-8", "ignore") if isinstance(result, bytes) else str(result)
			text = _("Unable to load %s: %s") % (filename, message)
		callFromThread(self.updateConfig, text)

	def updateConfig(self, text):
		if self.closed:
			return
		self.setTitle(_("Client configuration: %s") % self.username)
		self["detailtext"].setText(text)
		self["detailtext"].moveTop()

	def keyPageDown(self):
		self["detailtext"].pageDown()

	def keyPageUp(self):
		self["detailtext"].pageUp()

	def exit(self):
		self.closed = True
		self.close()


class OSCamServerInfo(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamServerInfo" position="0,0" size="1920,1080" backgroundColor="#10101010" title="Server Information" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="30,15" size="1860,60" font="Regular;38" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget name="infotext" position="30,85" size="1860,960" font="Regular;25" halign="left" valign="top" padding="24,16,24,16" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.closed = False
		self["infotext"] = ScrollLabel(_("Loading server information..."))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.exit, _("Close")), "cancel": (self.exit, _("Close")),
			"pageUp": (self.keyPageUp, _("Page up")), "up": (self.keyPageUp, _("Page up")),
			"pageDown": (self.keyPageDown, _("Page down")), "down": (self.keyPageDown, _("Page down"))
			}, prio=1, description=_("Server information"))
		callInThread(self.fetchInfo)

	def fetchInfo(self):
		ok, api, url, signstatus, result = self.openWebIF()
		tag = "ncam" if api == "ncamapi" else "oscam"
		data = self.parseWebIFJSON(result, tag) if ok else None
		if data is None:
			text = _("Unable to read server information: %s") % (result.decode("UTF-8", "ignore") if result else _("Invalid WebIF response"))
		else:
			sysinfo, status = data.get("sysinfo", {}), data.get("status", {})
			clients = status.get("client", [])
			lines = [_("Softcam: %s") % camDisplayName(api), _("WebIF API: %s") % api,
				_("Connected client entries: %d") % len(clients), ""]
			for key in sorted(sysinfo):
				value = sysinfo.get(key)
				if isinstance(value, (str, int, float)) and str(value).strip():
					lines.append("%s: %s" % (key.replace("_", " ").capitalize(), value))
			for key in ("version", "uptime", "starttime", "debug", "maxdebug"):
				if data.get(key) not in (None, ""):
					lines.append("%s: %s" % (key.capitalize(), data.get(key)))
			text = "\n".join(lines)
		callFromThread(self.updateInfo, text)

	def updateInfo(self, text):
		if self.closed:
			return
		self.setTitle(_("Server information"))
		self["infotext"].setText(text)
		self["infotext"].moveTop()

	def keyPageDown(self):
		self["infotext"].pageDown()

	def keyPageUp(self):
		self["infotext"].pageUp()

	def exit(self):
		self.closed = True
		self.close()


class OSCamReaderStats(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamReaderStats" position="0,0" size="1920,1080" backgroundColor="#10101010" title="Reader Statistics" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="15,15" size="1890,60" font="Regular;40" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1635,15" size="260,60" font="Regular;40" halign="right" valign="center" foregroundColor="#0092CBDF" backgroundColor="#10101010"><convert type="ClockToText">Format:%H:%M:%S</convert></widget>
			<widget name="stattext" position="30,90" size="1860,880" font="Regular;25" halign="left" valign="top" padding="24,18,24,18" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" scrollbarForegroundColor="black" />
			<eLabel name="blue" position="20,1010" size="10,65" backgroundColor="#000000ff" zPosition="1" />
			<widget source="key_blue" render="Label" position="40,1020" size="400,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" />
			<widget source="key_exit" render="Label" position="1730,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session, readerLabel):
		Screen.__init__(self, session)
		self.readerLabel = readerLabel
		self.closed = False
		self.fetchInProgress = False
		self["stattext"] = ScrollLabel(_("Loading statistics for %s...") % readerLabel)
		self["key_blue"] = StaticText(_("Refresh"))
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions"], {
			"ok": (self.exit, _("Close the screen")),
			"cancel": (self.exit, _("Close the screen")),
			"blue": (self.refreshStats, _("Refresh reader statistics")),
			"pageUp": (self.keyPageUp, _("Move up a page")),
			"up": (self.keyPageUp, _("Move up a page")),
			"pageDown": (self.keyPageDown, _("Move down a page")),
			"down": (self.keyPageDown, _("Move down a page"))
			}, prio=1, description=_("OSCam/NCam Reader Statistics Actions"))
		self.refreshStats()

	def refreshStats(self):
		if self.closed or self.fetchInProgress:
			return
		self.fetchInProgress = True
		self["stattext"].setText(_("Loading statistics for %s...") % self.readerLabel)
		callInThread(self.fetchStats)

	def fetchStats(self):
		try:
			ok, api, url, signstatus, result = self.openWebIF(part="readerstats", label=self.readerLabel, fmt="xml")
		except Exception as error:
			ok, api, result = False, None, str(error).encode("UTF-8", "ignore")
		if not ok:
			text = _("Unable to load reader statistics: %s") % result.decode("UTF-8", "ignore")
		else:
			try:
				root = XML(result)
				reader = root if root.tag == "reader" else root.find(".//reader")
				if reader is None:
					error = root.find(".//error")
					text = error.text.strip() if error is not None and error.text else _("The WebIF returned no statistics for this reader.")
				else:
					lines = [
						_("Reader: %s") % (reader.get("label") or self.readerLabel),
						_("Softcam: %s") % camDisplayName(api)
					]
					if root.get("version"):
						lines.append(_("Version: %s") % root.get("version"))
					if root.get("uptime"):
						lines.append(_("Server uptime: %s seconds") % root.get("uptime"))
					for attr in ("status", "state", "protocol", "type"):
						if reader.get(attr):
							lines.append(_("%s: %s") % (attr.capitalize(), reader.get(attr)))
					lines.append("")
					for key, title in (("emmstats", _("EMM statistics")), ("ecmstats", _("ECM statistics"))):
						node = reader.find(key)
						if node is None:
							continue
						lines.append(title)
						lines.append("-" * 100)
						if key == "emmstats":
							for attr, label in (("totalwritten", _("Total written")), ("totalskipped", _("Total skipped")), ("totalblocked", _("Total blocked")), ("totalerror", _("Total errors"))):
								if node.get(attr) is not None:
									lines.append("%s: %s" % (label, node.get(attr)))
							for emm in node.findall("emm"):
								count = (emm.text or "0").strip()
								lines.append("  %s / %s: %s" % (emm.get("result", _("unknown")), emm.get("type", _("unknown")), count))
						else:
							lines.append("%-10s %-38s %-24s %-12s %-12s %-12s" % (_("Requests"), _("Channel"), _("CAID:Prov:Srv"), _("Result"), _("Last time"), _("Avg time")))
							for ecm in node.findall("ecm"):
								count = (ecm.text or "0").strip()
								channel = ecm.get("channelname") or _("Unknown")
								caid = ecm.get("caid", "")
								provid = ecm.get("provid", "")
								srvid = ecm.get("srvid", "")
								caidinfo = ":".join(value for value in (caid, provid, srvid) if value)
								resultCode = ecm.get("rcs") or ecm.get("rc") or ""
								lines.append("%-10s %-38s %-24s %-12s %-12s %-12s" % (count, channel[:38], caidinfo, resultCode, ecm.get("lasttime", ""), ecm.get("avgtime", "")))
					if len(lines) <= 3:
						lines.append(_("No ECM or EMM statistics are available for this reader."))
					text = "\n".join(lines)
			except (ParseError, TypeError, ValueError) as error:
				text = _("Invalid reader statistics response: %s") % error
		callFromThread(self.updateStats, text)

	def updateStats(self, text):
		self.fetchInProgress = False
		if self.closed:
			return
		self.setTitle(_("Reader Statistics: %s") % self.readerLabel)
		self["stattext"].setText(text)
		self["stattext"].moveTop()

	def keyPageDown(self):
		self["stattext"].pageDown()

	def keyPageUp(self):
		self["stattext"].pageUp()

	def exit(self):
		self.closed = True
		self.close()


class OSCamReaderConfigParser(HTMLParser):
	def __init__(self):
		HTMLParser.__init__(self)
		self.lines = []
		self.skip = 0
		self.textarea = None
		self.textareaValue = []
		self.inSelect = None
		self.selectedOption = None

	def handle_starttag(self, tag, attrs):
		attrs = dict(attrs)
		if tag in ("script", "style"):
			self.skip += 1
			return
		if self.skip:
			return
		if tag in ("br", "p", "div", "tr", "h1", "h2", "h3", "table", "fieldset", "legend"):
			self.lines.append("\n")
		if tag == "input":
			name = attrs.get("name", "")
			value = attrs.get("value", "")
			if name:
				if attrs.get("type", "").lower() == "password" or any(word in name.lower() for word in ("pass", "pwd", "key", "secret")):
					value = _("(hidden)")
				self.lines.append("%s: %s\n" % (name, value or _("(not set)")))
		elif tag == "textarea":
			self.textarea = attrs.get("name", "")
			self.textareaValue = []
		elif tag == "select":
			self.inSelect = attrs.get("name", "")
			self.selectedOption = ""
		elif tag == "option" and self.inSelect is not None and "selected" in attrs:
			self.selectedOption = attrs.get("value", "")

	def handle_endtag(self, tag):
		if tag in ("script", "style") and self.skip:
			self.skip -= 1
		if tag == "textarea" and self.textarea:
			# Preserve the file's original line breaks and indentation. The
			# WebIF returns the configuration as textarea content, not as
			# ordinary HTML paragraph text.
			value = "".join(self.textareaValue).replace("\r\n", "\n").replace("\r", "\n")
			if any(word in self.textarea.lower() for word in ("pass", "pwd", "key", "secret")):
				value = _("(hidden)")
			self.lines.append("%s:\n%s\n" % (self.textarea, value.rstrip("\n") or _("(empty)")))
			self.textarea = None
			self.textareaValue = []
		if tag == "select" and self.inSelect:
			self.lines.append("%s: %s\n" % (self.inSelect, self.selectedOption or _("(not set)")))
			self.inSelect = None
			self.selectedOption = None
		if tag in ("br", "p", "div", "tr", "h1", "h2", "h3", "table", "fieldset", "legend"):
			self.lines.append("\n")

	def handle_data(self, data):
		if self.skip:
			return
		if self.textarea is not None:
			# Do not strip or collapse whitespace inside a textarea: it is
			# significant in OSCam/NCam configuration files.
			self.textareaValue.append(data)
			return
		if self.inSelect is not None:
			return
		text = " ".join(data.split())
		if text:
			self.lines.append(text + " ")

	def getText(self):
		return "".join(self.lines)


class OSCamReaderDetails(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamReaderDetails" position="0,0" size="1920,1080" backgroundColor="#10101010" title="OSCam Reader Details" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="30,15" size="1860,60" font="Regular;38" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget name="detailtext" position="30,85" size="1860,960" font="Regular;24" halign="left" valign="top" padding="24,16,24,16" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" scrollbarForegroundColor="black" />
		</screen>
		"""

	def __init__(self, session, readerLabel):
		Screen.__init__(self, session)
		self.readerLabel = readerLabel
		self.closed = False
		self["detailtext"] = ScrollLabel(_("Loading configuration for %s...") % readerLabel)
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.exit, _("Close the screen")),
			"cancel": (self.exit, _("Close the screen")),
			"pageUp": (self.keyPageUp, _("Move up a page")),
			"up": (self.keyPageUp, _("Move up a page")),
			"down": (self.keyPageDown, _("Move down a page")),
			"pageDown": (self.keyPageDown, _("Move down a page"))
			}, prio=1, description=_("OSCam Reader Details Actions"))
		callInThread(self.fetchReaderConfig)

	def fetchReaderConfig(self):
		# The files page exposes the complete active server configuration.
		# Use the matching filename for OSCam or NCam, rather than the
			# per-reader HTML form which omits many configuration details.
		filename = "ncam.server" if fileExists("/tmp/.ncam/ncam.version") else "oscam.server"
		ok, api, url, signstatus, result = self.openWebIF(part="serverfile", fmt="html", label=filename)
		if ok:
			try:
				parser = OSCamReaderConfigParser()
				parser.feed(result.decode("UTF-8", "replace"))
				text = parser.getText().strip()
				# Keep the server file useful for diagnostics without exposing
				# credentials or key material on screen.
				redacted = []
				for line in text.splitlines():
					key, separator, value = line.partition("=")
					if separator and any(token in key.strip().lower() for token in ("password", "passwd", "pwd", "aeskey", "boxkey", "deskey", "secret", "user")):
						line = "%s= %s" % (key, _("(hidden)"))
					redacted.append(line)
				text = "\n".join(redacted)
				if not text:
					text = _("The WebIF returned an empty server configuration file.")
			except Exception as error:
				text = _("Could not parse server configuration: %s") % error
		else:
			message = result.decode("UTF-8", "ignore") if isinstance(result, bytes) else str(result)
			text = _("Unable to load %s: %s") % (filename, message)
		callFromThread(self.updateReaderConfig, text)

	def updateReaderConfig(self, text):
		if self.closed:
			return
		self.setTitle(_("Reader configuration: %s") % self.readerLabel)
		self["detailtext"].setText(text)
		self["detailtext"].moveTop()

	def keyPageDown(self):
		self["detailtext"].pageDown()

	def keyPageUp(self):
		self["detailtext"].pageUp()

	def exit(self):
		self.closed = True
		self.close()


class OSCamClientDetails(Screen):
	skin = """
		<screen name="OSCamClientDetails" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCam Client Details" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget name="detailtext" position="15,80" size="1890,970" font="Regular;30" halign="left" valign="top" padding="18,12,18,12" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" scrollbarForegroundColor="black" />
		</screen>
		"""

	def __init__(self, session, client):
		Screen.__init__(self, session)
		self["detailtext"] = ScrollLabel("")
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.exit, _("Close the screen")),
			"cancel": (self.exit, _("Close the screen")),
			"pageUp": (self.keyPageUp, _("Move up a page")),
			"up": (self.keyPageUp, _("Move up a page")),
			"down": (self.keyPageDown, _("Move down a page")),
			"pageDown": (self.keyPageDown, _("Move down a page"))
			}, prio=1, description=_("OSCam Client Details Actions"))
		self.displayDetails(client)

	def displayDetails(self, client):
		connection = client.get("connection", {}) or {}
		request = client.get("request", {}) or {}
		times = client.get("times", {}) or {}
		name = client.get("name") or client.get("rname") or client.get("name_enc") or client.get("rname_enc") or _("Unknown")
		name = unquote(str(name))
		fields = [
			(_("Client"), name),
			(_("Type"), {"c": _("Client"), "p": _("Proxy"), "r": _("Reader"), "s": _("Server"), "h": _("Proxy server")}.get(str(client.get("type") or ""), str(client.get("type") or _("Unknown")))),
			(_("Protocol"), client.get("protocol") or _("n/a")),
			(_("Protocol details"), client.get("protocolext") or _("n/a")),
			(_("AU"), {"-1": _("ON"), "0": _("OFF"), "1": _("ACTIVE")}.get(str(client.get("au", "")), str(client.get("au") or _("n/a")))),
			(_("IP address"), connection.get("ip") or _("n/a")),
			(_("Port"), connection.get("port") or _("n/a")),
			(_("Connection status"), connection.get("status") or _("n/a")),
			(_("Reader"), connection.get("reader") or request.get("reader") or _("n/a")),
			(_("CAID"), request.get("caid") or _("n/a")),
			(_("Provider ID"), request.get("provid") or _("n/a")),
			(_("Service ID"), request.get("srvid") or _("n/a")),
			(_("Service"), request.get("chname") or _("n/a")),
			(_("Provider"), request.get("chprovider") or _("n/a")),
			(_("ECM time"), request.get("ecmtime") or _("n/a")),
			(_("Answered"), request.get("answered") or _("n/a")),
			(_("ECM result"), request.get("rc") or request.get("result") or _("n/a")),
			(_("Login time"), times.get("login") or _("n/a")),
			(_("Idle time"), times.get("idle") or _("n/a")),
		]
		self.setTitle(_("OSCam Client: %s") % name)
		self["detailtext"].setText("\n".join("%s: %s" % (label, value) for label, value in fields))
		self["detailtext"].moveTop()

	def keyPageDown(self):
		self["detailtext"].pageDown()

	def keyPageUp(self):
		self["detailtext"].pageUp()

	def exit(self):
		self.close()


class OSCamEntitlements(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamEntitlements" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCam Entitlements" flags="wfNoBorder" resolution="1920,1080">
			<widget name="logo" position="15,15" size="80,80" zPosition="5" alphatest="blend"/>
			<widget source="Title" render="Label" position="15,15" size="1920,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1710,15" size="210,90" font="Regular;75" noWrap="1" halign="center" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Default</convert>
			</widget>
			<widget source="global.CurrentTime" render="Label" position="1470,15" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Format:%A</convert>
			</widget>
			<widget source="global.CurrentTime" render="Label" position="1470,51" size="240,40" font="Regular;24" noWrap="1" halign="right" valign="bottom" foregroundColor="#00FFFFFF" backgroundColor="#1A0F0F0F" transparent="1">
				<convert type="ClockToText">Format:%e. %B</convert>
			</widget>
			<widget source="dheader0" render="Label" position="15,105" size="88,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader1" render="Label" position="105,105" size="103,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader2" render="Label" position="210,105" size="118,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader3" render="Label" position="330,105" size="268,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader4" render="Label" position="600,105" size="148,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader5" render="Label" position="750,105" size="163,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader6" render="Label" position="915,105" size="163,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="dheader7" render="Label" position="1080,105" size="825,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader0" render="Label" position="15,105" size="88,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader1" render="Label" position="105,105" size="208,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader2" render="Label" />
			<widget source="cheader3" render="Label" />
			<widget source="cheader4" render="Label" />
			<widget source="cheader5" render="Label" />
			<widget source="cheader6" render="Label" position="315,105" size="118,58" font="Regular;27" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader7" render="Label" position="435,105" size="313,58" font="Regular;27" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader8" render="Label" position="750,105" size="268,58" font="Regular;27" halign="left" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader9" render="Label" position="1020,105" size="88,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader10" render="Label" position="1110,105" size="88,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader11" render="Label" position="1200,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader12" render="Label" position="1275,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader13" render="Label" position="1350,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader14" render="Label" position="1425,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader15" render="Label" position="1500,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader16" render="Label" position="1575,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader17" render="Label" position="1650,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader18" render="Label" position="1725,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="cheader19" render="Label" position="1800,105" size="105,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<parameters>
				<parameter name="OSCamInfoBGcolors" value="0x10fef2e6, 0x10f0f4e5" />
			</parameters>
			<widget source="entitleslist" render="Listbox" position="15,165" size="1890,828" backgroundColor="#10b3b3b3" enableWrapAround="1" scrollbarMode="showOnDemand" >
				<convert type="TemplatedMultiContent">
					{"templates":  # index 0 is backgroundcolor
						{	"default": (36, [
							MultiContentEntryText(pos=(0,0), size=(88,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=1),  # Type
							MultiContentEntryText(pos=(90,0), size=(103,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=2),  # CAID
							MultiContentEntryText(pos=(195,0), size=(118,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=3),  # Provid
							MultiContentEntryText(pos=(315,0), size=(268,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=4),  # ID
							MultiContentEntryText(pos=(585,0), size=(148,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=5),  # Class
							MultiContentEntryText(pos=(735,0), size=(163,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=6),  # Start Date
							MultiContentEntryText(pos=(900,0), size=(163,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=7),  # Expire Date
							MultiContentEntryText(pos=(1065,0), size=(825,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=8)  # Name
							]),
							"entitlements": (36, [  # index 3 to 6 (Reshare, Hop, ShareID, RemoteID) are not used here
							MultiContentEntryText(pos=(0,0), size=(88,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=1),  # Caid
							MultiContentEntryText(pos=(90,0), size=(208,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=2),  # System
							MultiContentEntryText(pos=(300,0), size=(118,36), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=7),  # ProvIDs
							MultiContentEntryText(pos=(420,0), size=(313,36), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=8),  # Providers
							MultiContentEntryText(pos=(735,0), size=(268,36), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, color=0x000000, backcolor=MultiContentTemplateColor(0), text=9),  # Nodes
							MultiContentEntryText(pos=(1005,0), size=(88,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=10),  # Locals
							MultiContentEntryText(pos=(1095,0), size=(88,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=11),  # Count
							MultiContentEntryText(pos=(1185,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=12),  # Hop1
							MultiContentEntryText(pos=(1260,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=13),  # Hop2
							MultiContentEntryText(pos=(1335,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=14),  # Hopx
							MultiContentEntryText(pos=(1410,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=15),  # Curr
							MultiContentEntryText(pos=(1485,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=16),  # Res0
							MultiContentEntryText(pos=(1560,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=17),  # Res1
							MultiContentEntryText(pos=(1635,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=18),  # Res2
							MultiContentEntryText(pos=(1710,0), size=(73,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=19),  # Resx
							MultiContentEntryText(pos=(1785,0), size=(105,36), font=0, flags=RT_HALIGN_CENTER|RT_VALIGN_CENTER, color=0x000000, backcolor=MultiContentTemplateColor(0), text=20)  # Reshare
							])
						},
						"fonts": [gFont("Regular",27)], "itemHeight":36
					}
				</convert>
			</widget>
			<widget source="key_blue" render="Label" foregroundColor="blue" backgroundColor="blue" position="1150,1010" size="10,65" objectTypes="key_blue,StaticText">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_blue" render="Label" position="1170,1020" size="380,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff" objectTypes="key_blue,StaticText">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_OK" render="Label" position="1395,1020" size="60,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_detailed" render="Label" position="1470,1020" size="250,42" font="Regular;30" halign="left" valign="center" foregroundColor="#00ffffff">
				<convert type="ConditionalShowHide" />
			</widget>
			<widget source="key_exit" render="Label" position="1730,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>"""

	def __init__(self, session, readeruser):
		self.readeruser = readeruser
		Screen.__init__(self, session)
		webifok, api, url, signstatus, result = self.openWebIF()
		camname = {"oscamapi": "OSCam", "ncamapi": "NCam"}.get(api, camDisplayName(api))
		self.camName = camname
		self.actionsClosed = False
		self._fetchInProgress = False
		self.skinName = "OSCamEntitlements"
		self.setTitle(_("%samInfo: Entitlements for '%s'") % (camname, self.readeruser))
		self.dheaders = ["type", "CAID", "Provid", "ID", "Class", "Start Date", "Expire Date", "Name"]
		self.cheaders = ["CAID", "System", "Reshare", "Hop", "ShareID", "RemoteID", "ProvIDs", "Providers", "Nodes", "Locals", "Count", "Hop1", "Hop2", "Hopx", "Curr", "Res0", "Res1", "Res2", "Resx", "Reshare"]
		self.showall = False
		self.externalreader = False
		self.entitleslist = []
		self.clients = []
		for idx in range(len(self.dheaders)):
			self["dheader%s" % idx] = StaticText()
		for idx in range(len(self.cheaders)):
			self["cheader%s" % idx] = StaticText()
		self["logo"] = Pixmap()
		self["entitleslist"] = List([])
		self["key_blue"] = StaticText()
		self["key_OK"] = StaticText()
		self["key_detailed"] = StaticText()
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions"], {
			"ok": (self.keyOk, _("Show all details")),
			"cancel": (self.exit, _("Close the screen")),
			"blue": (self.keyBlue, _("Show all"))
			}, prio=1, description=_("%sInfo Actions") % camname)
		self.onLayoutFinish.append(self.onLayoutFinished)
		self.bgColors = parameters.get("OSCamInfoBGcolors", (0x10fcfce1, 0x10f1f6e6, 0x10e2e0ef))
		self.loop = eTimer()
		self.loop.callback.append(self._triggerEntitlementsUpdate)
		if config.oscaminfo.autoUpdate.value:
			self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def onLayoutFinished(self):
		if fileExists("/tmp/.ncam/ncam.version"):
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/NcamLogo.png")
		else:
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/OscamLogo.png")
		self["logo"].instance.setPixmapFromFile(Logo)
		self.showHideBlue()
		self.showHideKeyOk()
		self["entitleslist"].onSelectionChanged.append(self.showHideKeyOk)

		for idx in range(len(self.dheaders)):
			self["dheader%s" % idx].setText("")
		for idx in range(len(self.cheaders)):
			self["cheader%s" % idx].setText("")
		self._triggerEntitlementsUpdate()

	def _triggerEntitlementsUpdate(self):
		if self.actionsClosed or self._fetchInProgress:
			return
		self._fetchInProgress = True
		callInThread(self._fetchEntitlements)

	def _fetchEntitlements(self):
		try:
			entitleslist = self.getJSONentitlements()
			if not entitleslist:
				entitleslist = self.getJSONstats()
		except Exception as error:
			print(f"[{MODULE_NAME}] Entitlements refresh failed: {error}")
			entitleslist = []
		finally:
			self._fetchInProgress = False
		callFromThread(self._updateEntitlementsUI, entitleslist)

	def _updateEntitlementsUI(self, entitleslist):
		if self.actionsClosed:
			return
		camname = self.camName
		if entitleslist:
			if entitleslist[0][1] == "key":
				self["entitleslist"].style = "default"
				self.show_dheaders()
			elif len(entitleslist[0]) > 10:
				self["entitleslist"].style = "entitlements"
				self.show_cheaders()
			else:
				self["entitleslist"].style = "default"
				self.show_dheaders()
		self["entitleslist"].list = entitleslist
		self.setTitle(_("%sInfo: %s Entitlements for '%s'") % (camname, len(entitleslist), self.readeruser))
		self.entitleslist = entitleslist
		self.showHideBlue()
		self.showHideKeyOk()
		if not entitleslist:
			self.loop.stop()

	def getJSONentitlements(self):
		entitleslist = []
		webifok, api, url, signstatus, result = self.openWebIF(part="entitlement", label=self.readeruser)
		tag = {"oscamapi": ("oscam"), "ncamapi": ("ncam")}.get(api)
		json_data = self.parseWebIFJSON(result, tag) if webifok else None
		if json_data is not None:
			entitlements = json_data.get("entitlements", [])
			if entitlements:
				bgcoloridx = 0
				na = _("n/a")
				for entitle in entitlements:
					etype = entitle.get("type", na)
					caid = entitle.get("caid", na)
					provid = entitle.get("provid", na)
					eid = entitle.get("id", na)
					eclass = entitle.get("class", na)
					startdate = str(entitle.get("startDate") or "1999-01-01")[:10]
					expiredate = str(entitle.get("expireDate") or "1999-01-01")[:10]
					name = entitle.get("name", na)
					bgcolor = self.getBGColor(bgcoloridx)
					entitleslist.append((bgcolor, etype, caid, provid, eid, eclass, startdate, expiredate, name))
					bgcoloridx = (bgcoloridx + 1) % 2
		return entitleslist

	def getJSONstats(self):
		entitleslist = []
		self.externalreader = False
		webifok, api, url, signstatus, result = self.openWebIF()
		tag = {"oscamapi": ("oscam"), "ncamapi": ("ncam")}.get(api)
		json_data = self.parseWebIFJSON(result, tag) if webifok else None
		if json_data is not None:
			self.clients = json_data.get("status", {}).get("client", [])
			bgcoloridx = 0
			na = _("n/a")
			for client in self.clients:
				if client.get("type", "") in ["p", "r"] and client.get("rname_enc", "") == self.readeruser:
					for entitle in client.get("connection", {}).get("entitlements", []):
						bgcolor = self.getBGColor(bgcoloridx)
						caid = entitle.get("caid", "")
						if caid:
							provid = entitle.get("provid", na)
							expiredate = entitle.get("exp", na)
							entitleslist.append((bgcolor, "key", caid, provid, "", "", "", expiredate, "", "", "", "", "", "", "", "", "", "", "", "", ""))
							bgcoloridx = (bgcoloridx + 1) % 2
						else:
							self.externalreader = True
							entitleslist = self.getXMLentitlements()
			return entitleslist

	def getXMLentitlements(self):
		entitleslist = []
		webifok, api, url, signstatus, result = self.openWebIF(part="entitlement", label=self.readeruser, fmt="xml")
		if webifok and result:
			try:
				root = XML(result)
				reader = root.find("reader")
				if reader is None:
					return entitleslist
				bgcoloridx = 0
				cardlist = reader.find("cardlist")
				if cardlist is None:
					return entitleslist
				for card in cardlist.findall("card"):
					bgcolor = self.getBGColor(bgcoloridx)
					shareid_elem = card.find("shareid")
					remoteid_elem = card.find("remoteid")
					shareid = shareid_elem.text if shareid_elem is not None else ""
					remoteid = remoteid_elem.text if remoteid_elem is not None else ""
					caid = card.get("caid", "")
					system = card.get("system", "")
					reshare = card.get("reshare", "")
					hop = card.get("hop", "")
					providlist = []
					providerlist = []
					providers_elem = card.find("providers")
					if providers_elem is not None:
						for provider in providers_elem.findall("provider"):
							providlist.append(provider.get("provid", ""))
							if provider.text:
								providerlist.append(provider.text)
					provid = ", ".join(providlist)
					ptext = ", ".join(providerlist)
					nodelist = []
					nodes_elem = card.find("nodes")
					if nodes_elem is not None:
						for node in nodes_elem.findall("node"):
							if node.text:
								nodelist.append(node.text)
					ntext = ", ".join(nodelist)
					hoplist = []
					for client in getattr(self, "clients", []):
						if client.get("request", {}).get("caid", "") == caid:
							for entitle in client.get("connection", {}).get("entitlements", []):
								for key in ["locals", "cccount", "ccchop1", "ccchop2", "ccchopx", "ccccurr", "cccres0", "cccres1", "cccres2", "cccresx", "cccreshare"]:
									hoplist.append(entitle.get(key, ""))
							break
					if hoplist:
						entitleslist.append(tuple([bgcolor, caid, system, reshare, hop, shareid, remoteid, provid, ptext, ntext] + hoplist))
					elif self.showall:
						hoplist = [""] * 11
						entitleslist.append(tuple([bgcolor, caid, system, reshare, hop, shareid, remoteid, provid, ptext, ntext] + hoplist))
					bgcoloridx = (bgcoloridx + 1) % 2
			except ParseError as e:
				print(f"[{MODULE_NAME}] XML parse error in entitlements: {e}")
				return entitleslist
			except Exception as e:
				print(f"[{MODULE_NAME}] Unexpected error in XML entitlements: {e}")
				return entitleslist
		return entitleslist

	def show_dheaders(self):
		for idx in range(len(self.cheaders)):
			self["cheader%s" % idx].setText("")
		for idx, dheader in enumerate(self.dheaders):
			self["dheader%s" % idx].setText(dheader)

	def show_cheaders(self):
		for idx in range(len(self.dheaders)):
			self["dheader%s" % idx].setText("")
		for idx, cheader in enumerate(self.cheaders):
			self["cheader%s" % idx].setText(cheader)

	def showHideBlue(self):
		if self.externalreader:
			if self.showall:
				self["key_blue"].setText(_("Active only"))
			else:
				self["key_blue"].setText(_("Show all"))
		else:
			self["key_blue"].setText("")

	def showHideKeyOk(self):
		if self.externalreader and self.entitleslist:
			self["key_OK"].setText(_("OK"))
			self["key_detailed"].setText(_("Show details"))
		else:
			self["key_OK"].setText("")
			self["key_detailed"].setText("")

	def keyBlue(self):
		self.showall = not self.showall
		self.showHideBlue()
		self._triggerEntitlementsUpdate()

	def keyCallback(self):
		if config.oscaminfo.autoUpdate.value:
			self.loop.start(config.oscaminfo.autoUpdate.value * 1000, False)

	def keyOk(self):
		idx = self["entitleslist"].getSelectedIndex()
		if idx is not None and self.entitleslist and 0 <= idx < len(self.entitleslist):
			entitlement = self.entitleslist[idx]
			if self.externalreader:
				self.loop.stop()
				self.session.openWithCallback(self.keyCallback, OSCamEntitleDetails, entitlement)

	def exit(self):
		self.actionsClosed = True
		self.loop.stop()
		self.close()


class OSCamEntitleDetails(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamEntitleDetails" position="center,center" size="765,1080" backgroundColor="#10101010" title="OSCam EntitleDetails" flags="wfNoBorder" resolution="1920,1080">
			<widget name="logo" position="15,15" size="80,80" zPosition="5" alphatest="blend"/>
			<widget source="Title" render="Label" position="105,15" size="660,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<eLabel text="CAID" position="15,105" size="88,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel text="System" position="105,105" size="178,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel text="Reshare" position="285,105" size="118,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel text="Hop" position="405,105" size="73,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel text="ShareID" position="480,105" size="133,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<eLabel text="RemoteID" position="615,105" size="135,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="label0" render="Label" position="15,165" size="88,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<widget source="label1" render="Label" position="105,165" size="178,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<widget source="label2" render="Label" position="285,165" size="118,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<widget source="label3" render="Label" position="405,165" size="73,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<widget source="label4" render="Label" position="480,165" size="133,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<widget source="label5" render="Label" position="615,165" size="135,55" font="Regular;27" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#10fef2e6" />
			<eLabel text="ProvIDs" position="15,225" size="735,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="ProvIDlist" render="Listbox" position="15,285" size="735,195" font="Regular;27" itemHeight="40" foregroundColor="#00000000" backgroundColor="#10fef2e6" foregroundColorSelected="#00000000" backgroundColorSelected="#10fef2e6" halign="center" valign="center" scrollbarMode="showOnDemand" >
				<convert type="StringList" />
			</widget>
			<eLabel text="Providers" position="15,485" size="735,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="Providerlist" render="Listbox" position="15,545" size="735,195" font="Regular;27" itemHeight="40" foregroundColor="#00000000" backgroundColor="#10fef2e6" foregroundColorSelected="#00000000" backgroundColorSelected="#10fef2e6" halign="center" valign="center" scrollbarMode="showOnDemand" >
				<convert type="StringList" />
			</widget>
			<eLabel text="Nodes" position="15,745" size="735,58" font="Regular;27" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#105a5a5a" />
			<widget source="Nodelist" render="Listbox" position="15,805" size="735,195" font="Regular;27" itemHeight="40" foregroundColor="#00000000" backgroundColor="#10fef2e6" foregroundColorSelected="#00000000" backgroundColorSelected="#10fef2e6" halign="center" valign="center" scrollbarMode="showOnDemand" >
				<convert type="StringList" />
			</widget>
			<widget source="key_exit" render="Label" position="570,1020" size="150,42" font="Regular;30" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session, entitlement):
		def splitParts(slist, count):
			nlist = []
			for element in [slist[count * i:count * (i + 1)] for i in range(int(len(slist) / count + 1))]:
				elemstr = ", ".join(element)
				if elemstr:
					nlist.append(elemstr)
			return nlist

		Screen.__init__(self, session)
		self["logo"] = Pixmap()
		webifok, api, url, signstatus, result = self.openWebIF()
		camname = {"oscamapi": ("OSCam"), "ncamapi": ("NCam")}.get(api)
		self.skinName = "OSCamEntitleDetails"
		entitlelen = len(entitlement)
		self.setTitle(_("Entitlements for 'CAID %s'") % entitlement[1] if entitlelen else _("n/a"))
		for idx in range(len(entitlement)):
			if (idx + 1) < entitlelen:
				self["label%s" % idx] = StaticText(entitlement[idx + 1])
		self["ProvIDlist"] = List((splitParts(entitlement[7].split(", "), 6)) if entitlelen else _("n/a"))
		self['ProvIDlist'].selectionEnabled(0)
		self["Providerlist"] = List((splitParts(entitlement[8].split(", "), 2)) if entitlelen else _("n/a"))
		self['Providerlist'].selectionEnabled(0)
		self["Nodelist"] = List((splitParts(entitlement[9].split(", "), 2)) if entitlelen else _("n/a"))
		self['Nodelist'].selectionEnabled(0)
		self["key_exit"] = StaticText(_("Exit"))
		self["actions"] = HelpableActionMap(self, ["OkCancelActions"], {
			"ok": (self.close, _("Close the screen")),
			"cancel": (self.close, _("Close the screen")),
			}, prio=1, description=_("%sInfo Actions") % camname)
		self.onLayoutFinish.append(self.onLayoutFinished)

	def onLayoutFinished(self):
		if fileExists("/tmp/.ncam/ncam.version"):
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/NcamLogo.png")
		else:
			Logo = resolveFilename(SCOPE_CURRENT_SKIN, "icons/OscamLogo.png")
		self["logo"].instance.setPixmapFromFile(Logo)


class OSCamInfoCapability(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamInfoCapability" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCamInfo Capabilities" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="white" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1635,15" size="260,60" font="Regular;40" halign="right" valign="center" foregroundColor="#0092CBDF" backgroundColor="#10101010">
				<convert type="ClockToText">Format:%H:%M:%S</convert>
			</widget>
			<widget name="captext" position="15,70" size="1890,995" font="Fixed;24" halign="left" valign="top" padding="10,0,10,0" foregroundColor="black" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" scrollbarForegroundColor="black" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.skinName = "OSCamInfoCapability"
		webifok, api, url, signstatus, result = self.openWebIF()
		self.camName = camDisplayName(api)
		self.setTitle(_("%sInfo: Capabilities") % self.camName)
		self["captext"] = ScrollLabel(_("<no capabilities found>"))
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions"], {
			"ok": (self.exit, _("Close the screen")),
			"cancel": (self.exit, _("Close the screen")),
			"pageUp": (self.keyPageUp, _("Move up a page")),
			"up": (self.keyPageUp, _("Move up a page")),
			"down": (self.keyPageDown, _("Move down a page")),
			"pageDown": (self.keyPageDown, _("Move down a page"))
			}, prio=1, description=_("OSCamInfo Capability Actions"))
		self.onLayoutFinish.append(self.onLayoutFinished)

	def onLayoutFinished(self):
		self.displayCapabilities()

	def displayCapabilities(self):
		capok, result = self.getCapabilities()
		if capok:
			self["captext"].setText(result)
			self["captext"].moveTop()
		else:
			self["captext"].setText(_("Unexpected error accessing WebIF: %s" % result))

	def keyPageDown(self):
		self["captext"].pageDown()

	def keyPageUp(self):
		self["captext"].pageUp()

	def exit(self):
		self.close()


class OSCamInfoLog(Screen, OSCamGlobals):
	skin = """
		<screen name="OSCamInfoLog" position="center,center" size="1920,1080" backgroundColor="#10101010" title="OSCam/NcamInfo Log" flags="wfNoBorder" resolution="1920,1080">
			<widget source="Title" render="Label" position="15,15" size="1905,60" font="Regular;40" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#10101010" />
			<widget source="global.CurrentTime" render="Label" position="1635,15" size="260,60" font="Regular;40" halign="right" valign="center" foregroundColor="#0092CBDF" backgroundColor="#10101010">
				<convert type="ClockToText">Format:%H:%M:%S</convert>
			</widget>
			<widget name="logtext" position="15,70" size="1890,910" font="Regular;24" halign="left" valign="top" padding="10,0,10,0" foregroundColor="#00000000" backgroundColor="#ECEAF6" noWrap="0" scrollbarMode="showOnDemand" scrollbarForegroundColor="#00000000" />
			<eLabel position="20,990" size="10,55" backgroundColor="#000000ff" zPosition="1" />
			<widget source="key_blue" render="Label" position="40,1000" size="350,45" font="Regular;28" halign="left" valign="center" foregroundColor="white" />
			<eLabel position="480,990" size="10,55" backgroundColor="#00ffff00" zPosition="1" />
			<widget source="key_yellow" render="Label" position="500,1000" size="450,45" font="Regular;28" halign="left" valign="center" foregroundColor="white" />
			<widget source="key_exit" render="Label" position="1730,1000" size="150,45" font="Regular;28" halign="center" valign="center" foregroundColor="#00000000" backgroundColor="#00ffffff" />
		</screen>
		"""

	def __init__(self, session):
		Screen.__init__(self, session)
		webifok, api, url, signstatus, result = self.openWebIF()
		camname = {"oscamapi": ("OSCam"), "ncamapi": ("NCam")}.get(api)
		self.skinName = "OSCamInfoLog"
		self.setTitle(_("%sInfo: Log") % camname)
		self["logtext"] = ScrollLabel(_("<no log found>"))
		self["key_blue"] = StaticText(_("Pause updates"))
		self["key_yellow"] = StaticText(_("Filter: All"))
		self["key_exit"] = StaticText(_("Exit"))
		self.closed = False
		self.fetchInProgress = False
		self.paused = False
		self.filterText = ""
		self.latestLog = ""
		self["actions"] = HelpableActionMap(self, ["NavigationActions", "OkCancelActions", "ColorActions"], {
			"ok": (self.exit, _("Close the screen")), "cancel": (self.exit, _("Close the screen")),
			"pageUp": (self.keyPageUp, _("Move up a page")), "up": (self.keyPageUp, _("Move up a page")),
			"down": (self.keyPageDown, _("Move down a page")), "pageDown": (self.keyPageDown, _("Move down a page")),
			"blue": (self.togglePause, _("Pause or resume automatic updates")),
			"yellow": (self.chooseFilter, _("Filter log messages"))
			}, prio=1, description=_("%sInfo Log Actions") % camname)
		self.loop = eTimer()
		self.loop.callback.append(self._triggerLogUpdate)
		self.onLayoutFinish.append(self.onLayoutFinished)

	def onLayoutFinished(self):
		if config.oscaminfo.autoUpdateLog.value:
			self.loop.start(config.oscaminfo.autoUpdateLog.value * 1000, False)
		self._triggerLogUpdate()

	def _triggerLogUpdate(self):
		if self.closed or self.paused or self.fetchInProgress:
			return
		self.fetchInProgress = True
		def fetchLog():
			try:
				logok, result = self.updateLog()
			except Exception as error:
				logok, result = False, str(error)
			callFromThread(self._updateLogUI, logok, result)
		callInThread(fetchLog)

	def _updateLogUI(self, logok, result):
		self.fetchInProgress = False
		if self.closed:
			return
		if logok:
			self.latestLog = result
			if not self.paused:
				self.displayFilteredLog()
		else:
			self.loop.stop()
			self["logtext"].setText(_("Unexpected error accessing WebIF: %s") % result)

	def displayFilteredLog(self):
		lines = self.latestLog.splitlines()
		if self.filterText:
			needle = self.filterText.lower()
			lines = [line for line in lines if needle in line.lower()]
		self["logtext"].setText("\n".join(lines) if lines else _("No log lines match this filter."))
		self["logtext"].moveBottom()

	def togglePause(self):
		self.paused = not self.paused
		if self.paused:
			self.loop.stop()
			self["key_blue"].setText(_("Resume updates"))
		else:
			self["key_blue"].setText(_("Pause updates"))
			self._triggerLogUpdate()
			if config.oscaminfo.autoUpdateLog.value:
				self.loop.start(config.oscaminfo.autoUpdateLog.value * 1000, False)

	def chooseFilter(self):
		options = [(_("All messages"), ""), (_("Errors"), "error"), (_("Warnings"), "warning"), (_("ECM"), "ecm"), (_("Reader"), "reader"), (_("Client"), "client")]
		self.session.openWithCallback(self.filterSelected, ChoiceBox, title=_("Filter log messages"), list=options)

	def filterSelected(self, choice):
		if not choice:
			return
		self.filterText = choice[1]
		self["key_yellow"].setText(_("Filter: %s") % choice[0])
		self.displayFilteredLog()

	def keyPageDown(self):
		self["logtext"].pageDown()

	def keyPageUp(self):
		self["logtext"].pageUp()

	def exit(self):
		self.closed = True
		self.loop.stop()
		self.close()


class OSCamInfoSetup(Setup):
	def __init__(self, session):
		self.status = None
		self.oldIP = config.oscaminfo.ip.value
		self.oldPort = str(config.oscaminfo.port.value)
		Setup.__init__(self, session, setup="OSCamInfoSetup")

	def selectionChanged(self):
		Setup.selectionChanged(self)
		self.validate()

	def changedEntry(self):
		Setup.changedEntry(self)
		self.validate()

	def validate(self):
		footnote = None
		value = str(config.oscaminfo.ip.value or "").strip()
		if not value:
			footnote = _("IP address cannot be empty!")
		elif not (all(char.isalnum() or char in ".-" for char in value) and any(char.isalpha() for char in value)):
			try:
				ip_address(value)
			except ValueError:
				footnote = _("IP address is invalid!")
		self.status = footnote
		self.setFootnote(footnote)

	def keySave(self):
		port = str(config.oscaminfo.port.value).strip()
		try:
			portNumber = int(port)
			if not 1 <= portNumber <= 65535:
				raise ValueError
		except (TypeError, ValueError):
			self.status = _("WebIF port must be a number between 1 and 65535.")
		if self.status is None:
			try:
				getaddrinfo(str(config.oscaminfo.ip.value).strip(), portNumber)
			except (gaierror, OSError, TypeError, ValueError):
				self.status = _("Hostname or IP address cannot be resolved!")
		if self.status:
			self.setFootnote(self.status)
			self.session.open(MessageBox, self.status, type=MessageBox.TYPE_WARNING)
		else:
			Setup.keySave(self)


class OscamInfoMenu(OSCamInfo):
	def __init__(self, session):
		print("[OscamInfoMenu] Warning: OscamInfoMenu has been deprecated, use OSCamInfo instead!")
		OSCamInfo.__init__(self, session)
