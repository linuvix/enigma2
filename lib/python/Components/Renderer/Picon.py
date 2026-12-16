from collections import OrderedDict
from os import scandir, path as ospath
from re import sub

from enigma import ePixmap, ePicLoad, eServiceCenter, eServiceReference, iServiceInformation

from Components.config import config
from Components.Harddisk import harddiskmanager
from Components.Renderer.Renderer import Renderer
from Tools.Alternatives import GetWithAlternative
from Tools.Directories import pathExists, SCOPE_CURRENT_SKIN, SCOPE_SKINS, resolveFilename, sanitizeFilename


class PiconLocator:
	def __init__(self, piconDirectories=["picon"]):
		harddiskmanager.on_partition_list_change.append(self.__onPartitionChange)
		self.piconDirectories = piconDirectories
		self.activePiconPath = None
		self.searchPaths = []
		self.piconCache = OrderedDict()
		for mp in ("/usr/share/enigma2/", "/"):
			self.__onMountpointAdded(mp)
		for part in harddiskmanager.getMountedPartitions():
			self.__onMountpointAdded(part.mountpoint)

	def __onMountpointAdded(self, mountpoint):
		for piconDirectory in self.piconDirectories:
			try:
				path = ospath.join(mountpoint, piconDirectory) + "/"
				if ospath.isdir(path) and path not in self.searchPaths:
					with scandir(path) as it:
						if any(entry.name.endswith((".png", ".svg")) for entry in it):
							print("[PiconLocator] adding path:", path)
							self.searchPaths.append(path)
							self.piconCache.clear()
			except:
				pass

	def __onMountpointRemoved(self, mountpoint):
		for piconDirectory in self.piconDirectories:
			path = ospath.join(mountpoint, piconDirectory) + "/"
			try:
				self.searchPaths.remove(path)
				self.piconCache.clear()
				if self.activePiconPath == path:
					self.activePiconPath = None
				print("[PiconLocator] removed path:", path)
			except:
				pass

	def __onPartitionChange(self, why, part):
		if why == "add":
			self.__onMountpointAdded(part.mountpoint)
		elif why == "remove":
			self.__onMountpointRemoved(part.mountpoint)

	def findPicon(self, service):
		exts = [".png", ".svg"]
		if self.activePiconPath is not None:
			for ext in exts:
				pngname = self.activePiconPath + service + ext
				if pathExists(pngname):
					return pngname
		else:
			for path in self.searchPaths:
				for ext in exts:
					pngname = path + service + ext
					if pathExists(pngname):
						self.activePiconPath = path
						return pngname
		return ""

	def addSearchPath(self, value):
		if pathExists(value):
			if not value.endswith("/"):
				value += "/"
			if not value.startswith(("/media/net", "/media/autofs")) and value not in self.searchPaths:
				self.searchPaths.append(value)
				self.piconCache.clear()

	def getPiconName(self, serviceRef):
		if serviceRef is None:
			return ""
		cache_key = serviceRef.toString() if isinstance(serviceRef, eServiceReference) else serviceRef
		if cache_key in self.piconCache:
			self.piconCache.move_to_end(cache_key)
			return self.piconCache[cache_key]
		service = eServiceReference(serviceRef)
		if service.getPath().startswith("/") and serviceRef.startswith("1:"):  # for when serviceRef is a recording path
			info = eServiceCenter.getInstance().info(eServiceReference(serviceRef))
			refstr = info and info.getInfoString(service, iServiceInformation.sServiceref)
			serviceRef = refstr and eServiceReference(refstr).toCompareString()
		# remove the path and name fields, and replace ":" by "_"
		fields = GetWithAlternative(serviceRef).split(":", 10)[:10]
		if not fields or len(fields) < 10:
			return ""
		basenames = ["_".join(fields), (p := "1_0_1_%s_0_0_0") % (x := ("_".join(fields[3:7]))), p % (x[:-4] + "0000")]
		for basename in dict.fromkeys(basenames).keys():  # skip duplicates, maintain order
			if pngname := self.findPicon(basename):
				break
		if not pngname:  # picon by channel name
			if (sname := eServiceReference(serviceRef).getServiceName()) and "SID 0x" not in sname and (utf8_name := sanitizeFilename(sname).lower()) and utf8_name != "__":  # avoid lookups on zero length service names
				legacy_name = sub("[^a-z0-9]", "", utf8_name.replace("&", "and").replace("+", "plus").replace("*", "star"))  # legacy ascii service name picons
				pngname = self.findPicon(utf8_name) or legacy_name and self.findPicon(legacy_name) or self.findPicon(sub(r"(fhd|uhd|hd|sd|4k)$", "", utf8_name).strip()) or legacy_name and self.findPicon(sub(r"(fhd|uhd|hd|sd|4k)$", "", legacy_name).strip())
		if pngname:
			self.piconCache[cache_key] = pngname
			self.piconCache.move_to_end(cache_key)
			if len(self.piconCache) > 512:
				self.piconCache.popitem(last=False)
		return pngname


piconLocator = None

def invalidateListPicons():
	if piconLocator is not None:
		piconLocator.piconCache.clear()
		piconLocator.activePiconPath = None

def initPiconPaths():
	global piconLocator
	piconLocator = PiconLocator()


initPiconPaths()


def getPiconName(serviceRef):
	# The C++ listbox backend does not support a fallback for the channel list.
	# If we return an empty string, it draws nothing. We must return the default path here.
	pngname = piconLocator.getPiconName(serviceRef)
	if not pngname:
		pngname = resolveFilename(SCOPE_CURRENT_SKIN, "picon_default.png")
		if not pathExists(pngname):
			pngname = resolveFilename(SCOPE_SKINS, "skin_default/picon_default.png")
	return pngname



def getDefaultPiconPath():
	if piconLocator.activePiconPath:
		return piconLocator.activePiconPath
	if len(piconLocator.searchPaths) == 1:
		return piconLocator.searchPaths[0]

	def piconCount(path):
		try:
			with scandir(path) as entries:
				return sum(1 for entry in entries if entry.name.endswith((".png", ".svg")))
		except OSError:  # e.g. the folder was deleted or renamed after it was added
			return 0

	return max(piconLocator.searchPaths, key=piconCount, default=None)


class Picon(Renderer):
	def __init__(self):
		Renderer.__init__(self)
		self.pngname = None
		self.defaultpngname = resolveFilename(SCOPE_CURRENT_SKIN, "picon_default.png")

	def applySkin(self, desktop, parent):
		attribs = self.skinAttributes[:]
		for (attrib, value) in self.skinAttributes:
			if attrib == "path":
				piconLocator.addSearchPath(value)
				attribs.remove((attrib, value))
		self.skinAttributes = attribs
		rc = Renderer.applySkin(self, desktop, parent)
		self.changed((self.CHANGED_DEFAULT,))
		return rc

	GUI_WIDGET = ePixmap

	def changed(self, what):
		if self.instance:
			if what[0] in (self.CHANGED_DEFAULT, self.CHANGED_ALL, self.CHANGED_SPECIFIC):
				pngname = piconLocator.getPiconName(self.source.text)
				if not pathExists(pngname):  # no picon for service found
					pngname = self.defaultpngname
				if self.pngname != pngname:
					if pngname:
						self.instance.setScale(1)
						self.instance.setPixmapFromFile(pngname)
						self.instance.show()
					else:
						self.instance.hide()
					self.pngname = pngname
			elif what[0] == self.CHANGED_CLEAR:
				self.pngname = None
				self.instance.hide()

