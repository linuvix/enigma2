from os import path
import sys

from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Screens.Opkg import Opkg
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Components.Opkg import OpkgComponent
from enigma import getDesktop



class DmxcsaLayout(object):
	KEYS_Y = 642
	KEYS = (("key_red", 0xe11423, 60), ("key_green", 0x46d778, 280), ("key_yellow", 0xf4c400, 500), ("key_blue", 0x3c78f0, 720))

	def __init__(self):
		width = getDesktop(0).size().width()
		self.factor = 4.0 / 3.0 if width >= 1900 else 8.0 / 9.0

	def scale(self, value):
		return int(round(value * self.factor))

	def window(self, width, height):
		desktop = getDesktop(0).size()
		return max(0, (desktop.width() - self.scale(width)) // 2), max(0, (desktop.height() - self.scale(height)) // 2)


class DmxcsaSetup(Screen):
	def __init__(self, session):
		self.layout = DmxcsaLayout()
		self.skin = self.buildSkin()
		Screen.__init__(self, session)
		self.setTitle(_("Dmxcsa Module"))

		self["key_red"] = StaticText(_("Close"))
		self["key_green"] = StaticText()
		self["key_blue"] = StaticText()
		self["heading"] = Label(_("DMXCSA MODULE"))
		self["subheading"] = Label(_("MODULE MANAGEMENT"))
		self["status"] = Label()
		self["details"] = Label()
		self["hint"] = Label(_("Use the colour buttons below to manage the module or open the live monitor."))

		self["actions"] = ActionMap(["ColorActions", "SetupActions"], {
			"red": self.close,
			"cancel": self.close,
			"green": self.install,
			"blue": self.openMonitor,
			"ok": self.openMonitor,
		}, -1)
		self.refresh()

	def buildSkin(self):
		layout = self.layout
		scale = layout.scale
		x, y = layout.window(1280, 720)
		label = '<widget name="%s" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00%06x" backgroundColor="#00080809" transparent="1" halign="%s" valign="center" zPosition="2" />'
		skin = [
			'<screen name="DmxcsaSetup" position="%d,%d" size="%d,%d" flags="wfNoBorder" backgroundColor="#20000000">' % (x, y, scale(1280), scale(720)),
		]
		skin.append(label % ("heading", scale(70), scale(48), scale(760), scale(42), scale(28), 0xf5f5f5, "left"))
		skin.append(label % ("subheading", scale(72), scale(96), scale(900), scale(24), scale(15), 0x96969b, "left"))
		# Full red outlines match the monitor's framed panels; no divider above them.
		# Keep the panel interiors dark and readable over the transparent screen.
		panels = ((70, 150, 1140, 82), (70, 255, 1140, 325))
		for px, py, pw, ph in panels:
			skin.append('<eLabel position="%d,%d" size="%d,%d" backgroundColor="#002d2d32" zPosition="1" />' % (scale(px), scale(py), scale(pw), scale(ph)))
			for rx, ry, rw, rh in (
				(px, py, pw, 2),
				(px, py + ph - 2, pw, 2),
				(px, py, 2, ph),
				(px + pw - 2, py, 2, ph)
			):
				skin.append('<eLabel position="%d,%d" size="%d,%d" backgroundColor="#0046d778" zPosition="3" />' % (scale(rx), scale(ry), max(1, scale(rw)), max(1, scale(rh))))
		skin.append(label % ("status", scale(100), scale(164), scale(1060), scale(48), scale(25), 0xf5f5f5, "left"))
		skin.append(label % ("details", scale(100), scale(278), scale(1080), scale(280), scale(20), 0xf5f5f5, "left"))
		skin.append(label % ("hint", scale(100), scale(590), scale(1080), scale(30), scale(18), 0xc8c8cc, "left"))
		# Keep the same button positions and styling as the graphical monitor.
		for name, color, bx in (DmxcsaLayout.KEYS[0], DmxcsaLayout.KEYS[1], DmxcsaLayout.KEYS[3]):
			skin.append('<eLabel position="%d,%d" size="%d,%d" backgroundColor="#00%06x" zPosition="1" />' % (scale(bx), scale(DmxcsaLayout.KEYS_Y + 4), scale(16), scale(16), color))
			skin.append('<widget source="%s" render="Label" position="%d,%d" size="%d,%d" font="Regular;%d" foregroundColor="#00ffffff" backgroundColor="#00080809" transparent="1" valign="center" zPosition="2" />' % (name, scale(bx + 24), scale(DmxcsaLayout.KEYS_Y - 2), scale(190), scale(28), scale(20)))
		skin.append('</screen>')
		return "\n".join(skin)

	def openMonitor(self):
		if not self.isMonitorInstalled():
			self.session.openWithCallback(
				self.monitorInstallConfirmed,
				MessageBox,
				_("Download and install the graphical DMXCSA monitor from your image feed?"),
				MessageBox.TYPE_YESNO
			)
			return
		self.launchMonitor()

	def monitorInstallConfirmed(self, answer):
		if answer:
			self.session.openWithCallback(
				self.monitorInstallComplete,
				Opkg,
				[(OpkgComponent.CMD_INSTALL, {"package": "enigma2-plugin-extensions-dmxcsamonitor"})]
			)

	def monitorInstallComplete(self):
		if self.isMonitorInstalled():
			self.launchMonitor()
		else:
			self.session.open(MessageBox, _("The graphical monitor could not be installed. Check your image feed and network connection."), MessageBox.TYPE_INFO)
		self.refresh()

	def launchMonitor(self):
		try:
			from Plugins.Extensions.DmxcsaMonitor import monitor
			monitor.dmxcsaConfig.setup()
			monitor.dmxcsaConfig.start()
			self.session.open(monitor.DmxcsaMonitor)
		except Exception as error:
			print("[DmxcsaSetup] Unable to open graphical monitor: %s" % error)
			self.session.open(MessageBox, _("The graphical monitor could not be loaded. Try restarting Enigma2.\\n%s") % error, MessageBox.TYPE_INFO)

	def isPackageInstalled(self, package):
		status_files = (
			"/var/lib/opkg/status",
			"/usr/lib/opkg/status",
			"/var/lib/dpkg/status"
		)
		for filename in status_files:
			try:
				with open(filename, "r") as status:
					for paragraph in status.read().replace("\r\n", "\n").split("\n\n"):
						fields = {}
						for line in paragraph.splitlines():
							if ": " in line and not line.startswith(" "):
								key, value = line.split(": ", 1)
								fields[key] = value
						if fields.get("Package") == package:
							return fields.get("Status", "").endswith(" installed")
			except IOError:
				pass
		return False

	def isInstalled(self):
		return self.isPackageInstalled("dmxcsa")

	def isMonitorInstalled(self):
		package = "enigma2-plugin-extensions-dmxcsamonitor"
		if self.isPackageInstalled(package):
			return True

		# Manual installs may not be registered in the package database.
		plugin_relative_path = path.join("Plugins", "Extensions", "DmxcsaMonitor", "monitor.py")
		for plugin_root in sys.path:
			if plugin_root and path.isfile(path.join(plugin_root, plugin_relative_path)):
				return True

		# Check the common Enigma2 plugin locations as a fallback.
		for plugin_root in ("/usr/lib/enigma2/python", "/usr/lib/python"):
			if path.isfile(path.join(plugin_root, plugin_relative_path)):
				return True

		return False

	def monitorHint(self):
		if self.isMonitorInstalled():
			return _("Press BLUE to open the graphical monitor.")
		return _("Press BLUE to download the graphical monitor from your image feed.")

	def refresh(self):
		installed = self.isInstalled()
		active = path.exists("/proc/dmxcsa") or path.exists("/sys/module/dmxcsa")

		if installed and active:
			self["status"].setText(_("dmxcsa is installed and active"))
			self["details"].setText(_("The dmxcsa kernel module is loaded.") + "\\n" + self.monitorHint() + "\\n\\n" + self.compatibilityInfo())
			self["key_green"].setText(_("Uninstall"))
			self["key_blue"].setText(_("Monitor"))
		elif installed:
			self["status"].setText(_("dmxcsa is installed but not active"))
			self["details"].setText(_("The package is installed, but the kernel module is not loaded.") + "\\n" + self.monitorHint() + "\\n\\n" + self.compatibilityInfo())
			self["key_green"].setText(_("Uninstall"))
			self["key_blue"].setText("")
		elif active:
			self["status"].setText(_("dmxcsa module is active"))
			self["details"].setText(_("The kernel module is loaded, but the package manager does not report dmxcsa as installed.") + "\\n" + self.monitorHint() + "\\n\\n" + self.compatibilityInfo())
			self["key_green"].setText("")
			self["key_blue"].setText(_("Monitor"))
		else:
			self["status"].setText(_("dmxcsa is not installed"))
			self["details"].setText(_("An optional dmxcsa module is available from your image feed.\\nPress GREEN to install it.") + "\\n" + self.monitorHint() + "\\n\\n" + self.compatibilityInfo())
			self["key_green"].setText(_("Install"))
			self["key_blue"].setText("")

		self["key_blue"].setText(_("Monitor") if self.isMonitorInstalled() else _("Install Monitor"))

	def compatibilityInfo(self):
		return _("IMPORTANT: Choose ONE descrambling method.\\nUse dmxcsa OR StreamRelay/SoftCSA, never together.\\nDisable/remove StreamRelay lists/plugins and SoftCSA.\\nUse a normal channel list with dmxcsa.\\nYour CA client needs extended_cw_api = 1 in [dvbapi].\\nIf OSCam does not work, try pmt_mode = 0 in [dvbapi].\\nThe libdvbcsa1 library may remain installed.")

	def install(self):
		if self.isInstalled():
			active = path.exists("/proc/dmxcsa") or path.exists("/sys/module/dmxcsa")
			message = _("Uninstall the dmxcsa package? The kernel module is currently loaded and may remain active until the receiver is rebooted.") if active else _("Uninstall the dmxcsa package?")
			self.session.openWithCallback(
				self.uninstallFinished,
				MessageBox,
				message,
				MessageBox.TYPE_YESNO
			)
			return
		self.session.openWithCallback(
			self.installFinished,
			MessageBox,
			_("Install dmxcsa? First disable/remove StreamRelay lists/plugins and SoftCSA. Do not use these methods together."),
			MessageBox.TYPE_YESNO
		)

	def installFinished(self, answer):
		if answer:
			self.session.openWithCallback(
				self.installComplete,
				Opkg,
				[(OpkgComponent.CMD_INSTALL, {"package": "dmxcsa"})]
			)

	def installComplete(self):
		self.refresh()

	def uninstallFinished(self, answer):
		if answer:
			self.session.openWithCallback(
				self.uninstallComplete,
				Opkg,
				[(OpkgComponent.CMD_REMOVE, {"package": "dmxcsa"})]
			)

	def uninstallComplete(self):
		self.refresh()
