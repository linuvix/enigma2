from Components.Converter.Converter import Converter
from time import localtime, strftime
from Components.Element import cached


class ClockToText(Converter):
	DEFAULT = 0
	WITH_SECONDS = 1
	IN_MINUTES = 2
	DATE = 3
	FORMAT = 4
	AS_LENGTH = 5
	TIMESTAMP = 6
	FULL = 7
	SHORT_DATE = 8
	LONG_DATE = 9
	VFD = 10
	AS_LENGTHHOURS = 11
	AS_LENGTHSECONDS = 12
	FULL_DATE = 13

	def __init__(self, type):
		Converter.__init__(self, type)

		self.fix = ""
		if ';' in type:
			type, self.fix = type.split(';', 1)

		if type == "WithSeconds":
			self.type = self.WITH_SECONDS
		elif type == "InMinutes":
			self.type = self.IN_MINUTES
		elif type == "Date":
			self.type = self.DATE
		elif type == "AsLength":
			self.type = self.AS_LENGTH
		elif type == "AsLengthHours":
			self.type = self.AS_LENGTHHOURS
		elif type == "AsLengthSeconds":
			self.type = self.AS_LENGTHSECONDS
		elif type == "Timestamp":
			self.type = self.TIMESTAMP
		elif type == "Full":
			self.type = self.FULL
		elif type == "ShortDate":
			self.type = self.SHORT_DATE
		elif type == "LongDate":
			self.type = self.LONG_DATE
		elif type == "FullDate":
			self.type = self.FULL_DATE
		elif type == "VFD":
			self.type = self.VFD
		elif "Format" in type:
			self.type = self.FORMAT
			self.fmt_string = type[7:]
		else:
			self.type = self.DEFAULT

	def _fix_space(self, text, hour):
		if "Proportional" in self.fix and hour < 10:
			return " " + text
		if "NoSpace" in self.fix:
			return text.lstrip(' ')
		return text

	def _format_timestamp(self, timestamp):
		"""Format one Unix timestamp using the selected clock/date format."""
		try:
			t = localtime(timestamp)
		except (OverflowError, OSError, ValueError, TypeError):
			return "OVFL"

		if self.type == self.WITH_SECONDS:
			return self._fix_space("%2d:%02d:%02d" % (
				t.tm_hour, t.tm_min, t.tm_sec
			), t.tm_hour)
		elif self.type == self.DEFAULT:
			return self._fix_space("%2d:%02d" % (
				t.tm_hour, t.tm_min
			), t.tm_hour)
		elif self.type == self.DATE:
			d = _("%A %e %B %Y")
		elif self.type == self.FULL:
			d = _("%a %e/%m  %-H:%M")
		elif self.type == self.SHORT_DATE:
			d = _("%a %e/%m")
		elif self.type == self.LONG_DATE:
			d = _("%A %e %B")
		elif self.type == self.FULL_DATE:
			d = _("%a %e %B %Y")
		elif self.type == self.VFD:
			d = _("%k:%M %e/%m")
		elif self.type == self.FORMAT:
			d = self.fmt_string
		else:
			return ""
		return strftime(d, t)

	@cached
	def getText(self):
		time = self.source.time
		if time is None:
			return ""

		# EventTime:Times supplies exactly two Unix timestamps (start, end).
		# Duration-oriented ClockToText modes do not apply to timestamp pairs.
		if isinstance(time, tuple):
			if len(time) != 2:
				return ""
			if self.type == self.TIMESTAMP:
				return " - ".join(str(timestamp) for timestamp in time)
			if self.type not in (
				self.DEFAULT, self.WITH_SECONDS, self.DATE, self.FULL,
				self.SHORT_DATE, self.LONG_DATE, self.FULL_DATE,
				self.VFD, self.FORMAT
			):
				return ""
			return " - ".join(
				self._format_timestamp(timestamp) for timestamp in time
			)

		# Handle duration values exactly as in the original converter.
		if self.type == self.IN_MINUTES:
			return _("%d min") % (time / 60)
		elif self.type == self.AS_LENGTH:
			if time < 0:
				return ""
			return "%d:%02d" % (time / 60, time % 60)
		elif self.type == self.AS_LENGTHHOURS:
			if time < 0:
				return ""
			return "%d:%02d" % (time / 3600, time / 60 % 60)
		elif self.type == self.AS_LENGTHSECONDS:
			if time < 0:
				return ""
			return "%d:%02d:%02d" % (
				time / 3600, time / 60 % 60, time % 60
			)
		elif self.type == self.TIMESTAMP:
			return str(time)

		return self._format_timestamp(time)

	text = property(getText)
