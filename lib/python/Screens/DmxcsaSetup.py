from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Screens.Opkg import Opkg
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Components.Opkg import OpkgComponent

import os


class DmxcsaSetup(Screen):
	skin = """
		<screen name="DmxcsaSetup" position="center,center" size="560,260" title="dmxcsa">
			<ePixmap pixmap="buttons/red.png" position="0,0" size="140,40" alphatest="on" />
			<ePixmap pixmap="buttons/green.png" position="140,0" size="140,40" alphatest="on" />
			<widget source="key_red" render="Label" position="0,0" zPosition="1" size="140,40" font="Regular;20" halign="center" valign="center" backgroundColor="#9f1313" transparent="1" />
			<widget source="key_green" render="Label" position="140,0" zPosition="1" size="140,40" font="Regular;20" halign="center" valign="center" backgroundColor="#1f771f" transparent="1" />
			<widget name="status" position="15,60" size="530,45" font="Regular;22" />
			<widget name="details" position="15,115" size="530,100" font="Regular;18" />
		</screen>"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_("dmxcsa module"))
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
