from Components.Converter.StringList import StringList
from Components.Renderer.Listbox import Listbox

from enigma import eListbox


class TemplatedMultiContent(StringList):
	"""Turns a python tuple list into a multi-content list which can be used in a listbox renderer."""

	def __init__(self, args):
		StringList.__init__(self, args)
		# Keep these imports local: skin templates evaluate expressions in this scope.
		import enigma
		from enigma import BT_KEEP_ASPECT_RATIO, BT_SCALE, RT_BLEND, RT_HALIGN_CENTER, RT_HALIGN_LEFT, RT_HALIGN_RIGHT, RT_VALIGN_BOTTOM, RT_VALIGN_CENTER, RT_VALIGN_TOP, RT_WRAP, eListboxPythonMultiContent, gFont
		from skin import parseFont, getSkinFactor
		from Components.MultiContent import MultiContentEntryLinearGradient, MultiContentEntryLinearGradientAlphaBlend, MultiContentEntryPixmap, MultiContentEntryPixmapAlphaBlend, MultiContentEntryPixmapAlphaTest, MultiContentEntryProgress, MultiContentEntryProgressPixmap, MultiContentEntryRectangle, MultiContentEntryText, MultiContentTemplateColor

		# Used by OpenViX skins which calculate dimensions in their template expression.
		f = getSkinFactor()

		# Optional flags are exposed by some image builds, but not all OpenPLi builds.
		# Add them to the skin expression scope only when the enigma module provides them.
		loc = locals()
		optionalConstants = (
			"BT_ALPHABLEND", "BT_ALPHATEST", "BT_ALIGN_CENTER", "BT_FIXRATIO",
			"BT_HALIGN_CENTER", "BT_HALIGN_LEFT", "BT_HALIGN_RIGHT",
			"BT_VALIGN_BOTTOM", "BT_VALIGN_CENTER", "BT_VALIGN_TOP",
			"GRADIENT_HORIZONTAL", "GRADIENT_VERTICAL", "RADIUS_ALL",
			"RADIUS_BOTTOM", "RADIUS_BOTTOM_LEFT", "RADIUS_BOTTOM_RIGHT",
			"RADIUS_LEFT", "RADIUS_RIGHT", "RADIUS_TOP", "RADIUS_TOP_LEFT",
			"RADIUS_TOP_RIGHT", "RT_ELLIPSIS",
		)
		loc.update((name, getattr(enigma, name)) for name in optionalConstants if hasattr(enigma, name))

		# OpenATV-style alignment names are aliases for the equivalent OpenPLi flags.
		loc.setdefault("BT_HALIGN_CENTER", RT_HALIGN_CENTER)
		loc.setdefault("BT_HALIGN_LEFT", RT_HALIGN_LEFT)
		loc.setdefault("BT_HALIGN_RIGHT", RT_HALIGN_RIGHT)
		loc.setdefault("BT_VALIGN_BOTTOM", RT_VALIGN_BOTTOM)
		loc.setdefault("BT_VALIGN_CENTER", RT_VALIGN_CENTER)
		loc.setdefault("BT_VALIGN_TOP", RT_VALIGN_TOP)

		del loc["self"]
		del loc["args"]
		self.active_style = object()
		self.template = eval(args, {}, loc)
		self.scale = None
		self.orientations = {
			"orHorizontal": eListbox.orHorizontal,
			"horizontal": eListbox.orHorizontal,
			"orVertical": eListbox.orVertical,
			"vertical": eListbox.orVertical,
			"orGrid": eListbox.orGrid,
			"grid": eListbox.orGrid,
		}

		if "fonts" not in self.template:
			print("[TemplatedMultiContent] Error: All templates must include a 'fonts' entry!")
		if "template" in self.template or "templates" in self.template:
			if "template" in self.template or "default" in self.template.get("templates", {}):
				if "template" not in self.template:
					templateDefault = self.template["templates"]["default"]
					self.template["itemSize"] = templateDefault[0]
					self.template["template"] = templateDefault[1]
					if len(templateDefault) > 2:
						self.template["selectionEnabled"] = templateDefault[2]
					if len(templateDefault) > 3:
						self.template["scrollbarMode"] = templateDefault[3]
					if len(templateDefault) > 5:
						self.template["itemWidth"] = templateDefault[4]
						self.template["orientation"] = templateDefault[5]
				if "itemHeight" not in self.template and "itemSize" not in self.template:
					print("[TemplatedMultiContent] Error: All 'template' entries must include an 'itemHeight' or 'itemSize' entry!")
			else:
				print("[TemplatedMultiContent] Error: All 'templates' must include a 'default' template!")
		else:
			print("[TemplatedMultiContent] Error: All TemplatedMultiContent converters must include either a 'template' or 'templates' entry!")

	def changed(self, what):
		if not self.content:
			from enigma import eListboxPythonMultiContent
			self.content = eListboxPythonMultiContent()
			for index, font in enumerate(self.template["fonts"]):
				self.content.setFont(index, font)

		if what[0] == self.CHANGED_SPECIFIC and what[1] == "style":
			pass
		elif self.source:
			if self.scale is None:
				for element in self.downstream_elements:
					if isinstance(element, Listbox):
						scale = getattr(element, "scale", None)
						if scale and (scale[0][0] != scale[0][1] or scale[1][0] != scale[1][1]):
							self.scale = scale
							self.active_style = object()
						break
			try:
				contentList = [item if isinstance(item, (list, tuple)) else (item,) for item in self.source.list]
			except Exception as error:
				print(f"[TemplatedMultiContent] Error normalising list: {error}.")
				contentList = self.source.list
			self.content.setList(contentList)

		self.setTemplate()
		self.downstream_elements.changed(what)

	def scaleTemplate(self, template, itemheight, itemwidth):
		from enigma import gFont

		scaleFactorVertical = self.scale[1][0] / self.scale[1][1]
		scaleFactorHorizontal = self.scale[0][0] / self.scale[0][1]
		if itemheight is not None:
			itemheight = int(itemheight * scaleFactorVertical)
		if itemwidth is not None:
			itemwidth = int(itemwidth * scaleFactorHorizontal)

		fonts = [
			gFont(font.family, int(font.pointSize * scaleFactorVertical))
			for font in self.template["fonts"]
		]
		scaledtemplate = []
		for content in template:
			elements = list(content)
			# MultiContent entries are (TYPE, x, y, width, height, ...).
			elements[1] = int(elements[1] * scaleFactorHorizontal)
			elements[2] = int(elements[2] * scaleFactorVertical)
			elements[3] = int(elements[3] * scaleFactorHorizontal)
			elements[4] = int(elements[4] * scaleFactorVertical)
			scaledtemplate.append(tuple(elements))
		return scaledtemplate, itemheight, itemwidth, fonts

	def setTemplate(self):
		if self.source:
			style = self.source.style
			if style == self.active_style:
				return

			templates = self.template.get("templates")
			template = self.template.get("template")
			itemheight = self.template.get("itemHeight")
			itemwidth = self.template.get("itemWidth")
			orientation = self.template.get("orientation")
			selectionEnabled = self.template.get("selectionEnabled", True)
			scrollbarMode = self.template.get("scrollbarMode", "showOnDemand")

			if itemheight is not None and itemwidth is None:
				itemwidth = itemheight
			if "itemSize" in self.template:
				size = self.template["itemSize"]
				if isinstance(size, (tuple, list)):
					itemwidth, itemheight = size[0], size[1]
				else:
					itemwidth = itemheight = size

			if templates and style and style in templates:
				styleTemplate = templates[style]
				template = styleTemplate[1]
				size = styleTemplate[0]
				if isinstance(size, (tuple, list)):
					itemwidth, itemheight = size[0], size[1]
				else:
					itemwidth = itemheight = size
				if len(styleTemplate) > 2 and styleTemplate[2] is not None:
					selectionEnabled = styleTemplate[2]
				if len(styleTemplate) > 3 and styleTemplate[3] is not None:
					scrollbarMode = styleTemplate[3]
				if len(styleTemplate) > 5:
					itemwidth = styleTemplate[4]
					orientation = styleTemplate[5]

			if self.scale is not None and (self.scale[0][0] != self.scale[0][1] or self.scale[1][0] != self.scale[1][1]):
				template, itemheight, itemwidth, fonts = self.scaleTemplate(template, itemheight, itemwidth)
				for index, font in enumerate(fonts):
					self.content.setFont(index, font)

			self.content.setTemplate(template)
			if orientation is not None:
				self.content.setOrientation(self.orientations.get(orientation, self.orientations["orVertical"]))
			if itemwidth is not None:
				self.content.setItemWidth(int(itemwidth))
			if itemheight is not None:
				self.content.setItemHeight(int(itemheight))
			self.selectionEnabled = selectionEnabled
			self.scrollbarMode = scrollbarMode
			self.active_style = style
