from Components.Converter.Converter import Converter
from Components.Converter.Poll import Poll
from time import time
from Components.Element import cached, ElementError


class EventTime(Poll, Converter):
	STARTTIME = 0
	ENDTIME = 1
	REMAINING = 2
	PROGRESS = 3
	DURATION = 4
	TIMES = 5

	def __init__(self, type):
		Converter.__init__(self, type)
		Poll.__init__(self)
		if type == "EndTime":
			self.type = self.ENDTIME
		elif type == "Remaining":
			self.type = self.REMAINING
			self.poll_interval = 60 * 1000
			self.poll_enabled = True
		elif type == "StartTime":
			self.type = self.STARTTIME
		elif type == "Duration":
			self.type = self.DURATION
		elif type == "Progress":
			self.type = self.PROGRESS
			self.poll_interval = 30 * 1000
			self.poll_enabled = True
		elif type == "Times":
			self.type = self.TIMES
		else:
			raise ElementError(
				"'%s' is not <StartTime|EndTime|Remaining|Duration|Progress|Times> for EventTime converter" % type
			)

	@cached
	def getTime(self):
		# Progress is a value, not a time: return None rather than asserting.
		if self.type == self.PROGRESS:
			return None

		event = self.source.event
		if event is None:
			return None

		start = event.getBeginTime()
		if self.type == self.STARTTIME:
			return start

		duration = event.getDuration()
		if self.type == self.DURATION:
			return duration
		if self.type == self.TIMES:
			# A pair of Unix timestamps consumed by ClockToText.
			return start, start + duration

		end = start + duration
		if self.type == self.ENDTIME:
			return end
		if self.type == self.REMAINING:
			# RemainingToText expects (duration, remaining).
			return duration, end - int(time())
		return None

	@cached
	def getValue(self):
		# Only Progress has a meaningful value.
		if self.type != self.PROGRESS:
			return None

		event = self.source.event
		if event is None:
			return None

		progress = int(time()) - event.getBeginTime()
		duration = event.getDuration()
		if duration > 0 and progress >= 0:
			if progress > duration:
				progress = duration
			return progress * 1000 / duration
		return None

	time = property(getTime)
	value = property(getValue)
	range = 1000

	def changed(self, what):
		Converter.changed(self, what)
		if self.type == self.PROGRESS and len(self.downstream_elements):
			if not self.source.event and self.downstream_elements[0].visible:
				self.downstream_elements[0].visible = False
			elif self.source.event and not self.downstream_elements[0].visible:
				self.downstream_elements[0].visible = True
