from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Screens.Opkg import Opkg
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Components.Opkg import OpkgComponent
from enigma import getDesktop

import os


class DmxcsaSetup(Screen):
	def buildSkin(self, width, height):
		# Scale the layout with the output resolution. Keep a sensible minimum
		# for SD skins and cap the scale so WQHD screens remain readable.
		scale = max(0.8, min(1.8, height / 720.0))
		w = int(560 * scale)
		h = int(260 * scale)
		button_w = int(140 * scale)
		button_h = int(40 * scale)
		font = int(20 * scale)
		status_font = int(22 * scale)
		details_font = int(18 * scale)
		margin = int(15 * scale)
		return """
		<screen name="DmxcsaSetup" position="center,center" size="%d,%d" title="Dmxcsa Module">
			<ePixmap pixmap="buttons/red.png" position="0,0" size="%d,%d" alphatest="on" />
			<ePixmap pixmap="buttons/green.png" position="%d,0" size="%d,%d" alphatest="on" />
			<widget source="key_red" render="Label" position="0,0" zPosition="1" size="%d,%d" font="Regular;%d" halign="center" valign="center" backgroundColor="#9f1313" transparent="1" />
			<widget source="key_green" render="Label" position="%d,0" zPosition="1" size="%d,%d" font="Regular;%d" halign="center" valign="center" backgroundColor="#1f771f" transparent="1" />
			<widget name="status" position="%d,%d" size="%d,%d" font="Regular;%d" />
			<widget name="details" position="%d,%d" size="%d,%d" font="Regular;%d" />
		</screen>""" % (
			w, h, button_w, button_h, button_w, button_w, button_h,
			button_w, button_h, font, button_w, button_w, button_h, font,
			margin, int(60 * scale), w - 2 * margin, int(45 * scale), status_font,
			margin, int(115 * scale), w - 2 * margin, h - int(130 * scale), details_font
		)

	def __init__(self, session):
		self.skin = self.buildSkin(getDesktop(0).size().width(), getDesktop(0).size().height())
		Screen.__init__(self, session)
		self.setTitle(_("Dmxcsa Module"))
		self["key_red"] = StaticText(_("Close"))
		self["key_green"] = StaticText()
		self["status"] = Label()
		self["details"] = Label()
		self["actions"] = ActionMap(["ColorActions", "SetupActions"], {
			"red": self.close,
			"cancel": self.close,
			"green": self.install,
			"ok": self.install
		}, -1)
		self.refresh()

	def isInstalled(self):
		status_files = (
			"/var/lib/opkg/status",
			"/usr/lib/opkg/status",
			"/var/lib/dpkg/status"
		)
		for filename in status_files:
			try:
				with open(filename, "r") as status:
					for paragraph in status.read().split("\n\n"):
						fields = {}
						for line in paragraph.splitlines():
							if ": " in line and not line.startswith(" "):
								key, value = line.split(": ", 1)
								fields[key] = value
						if fields.get("Package") == "dmxcsa":
								return fields.get("Status", "").endswith(" installed")
			except IOError:
				pass
		return False

	def refresh(self):
		installed = self.isInstalled()
		active = os.path.exists("/proc/dmxcsa") or os.path.exists("/sys/module/dmxcsa")
		if installed and active:
			self["status"].setText(_("dmxcsa is installed and active"))
			self["details"].setText(_("The dmxcsa kernel module is loaded.\nSee /proc/dmxcsa for live module status."))
			self["key_green"].setText("")
		elif installed:
			self["status"].setText(_("dmxcsa is installed but not active"))
			self["details"].setText(_("The package is installed, but the kernel module is not loaded.\nA reboot may be required after installation."))
			self["key_green"].setText("")
		elif active:
			self["status"].setText(_("dmxcsa module is active"))
			self["details"].setText(_("The kernel module is loaded, but the package manager does not report dmxcsa as installed."))
			self["key_green"].setText("")
		else:
			self["status"].setText(_("dmxcsa is not installed"))
			self["details"].setText(_("An optional dmxcsa module is available from your image feed.\nPress OK or GREEN to install it."))
			self["key_green"].setText(_("Install"))

	def install(self):
		if self.isInstalled():
			self.refresh()
			return
		self.session.openWithCallback(
			self.installFinished,
			MessageBox,
			_("Install the optional dmxcsa kernel module from the image feed?"),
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
