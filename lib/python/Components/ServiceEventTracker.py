import traceback


def _safeCallback(callback, *args):
	"""Run an extension callback without breaking Enigma2 event dispatch."""
	try:
		callback(*args)
	except Exception:
		print("[ServiceEventTracker] Exception in extension callback:")
		traceback.print_exc()


InfoBarCount = 0


class InfoBarBase:

	onInfoBarOpened = []
	onInfoBarClosed = []

	@staticmethod
	def connectInfoBarOpened(fnc):
		if not fnc in InfoBarBase.onInfoBarOpened:
			InfoBarBase.onInfoBarOpened.append(fnc)

	@staticmethod
	def disconnectInfoBarOpened(fnc):
		if fnc in InfoBarBase.onInfoBarOpened:
			InfoBarBase.onInfoBarOpened.remove(fnc)

	@staticmethod
	def infoBarOpened(infobar):
		for x in tuple(InfoBarBase.onInfoBarOpened):
			_safeCallback(x, infobar)

	@staticmethod
	def connectInfoBarClosed(fnc):
		if not fnc in InfoBarBase.onInfoBarClosed:
			InfoBarBase.onInfoBarClosed.append(fnc)

	@staticmethod
	def disconnectInfoBarClosed(fnc):
		if fnc in InfoBarBase.onInfoBarClosed:
			InfoBarBase.onInfoBarClosed.remove(fnc)

	@staticmethod
	def infoBarClosed(infobar):
		for x in tuple(InfoBarBase.onInfoBarClosed):
			_safeCallback(x, infobar)

	def __init__(self, steal_current_service=False):
		# Some third-party screens expect this OpenViX-compatible attribute even
		# when they do not inherit InfoBarShowHide.
		self.av_config = {}
		if steal_current_service:
			ServiceEventTracker.setActiveInfoBar(self, None, None)
		else:
			nav = self.session.nav
			ServiceEventTracker.setActiveInfoBar(self, not steal_current_service and nav.getCurrentService(), nav.getCurrentlyPlayingServiceOrGroup())
		self.onClose.append(self.__close)
		InfoBarBase.infoBarOpened(self)
		global InfoBarCount
		InfoBarCount += 1

	def __close(self):
		ServiceEventTracker.popActiveInfoBar()
		InfoBarBase.infoBarClosed(self)
		global InfoBarCount
		InfoBarCount -= 1


class ServiceEventTracker:
	"""Tracks service events into a screen"""
	InfoBarStack = []
	InfoBarStackSize = 0
	oldServiceStr = None
	EventMap = {}
	navcore = None

	@staticmethod
	def event(evt):
		set = ServiceEventTracker
		func_list = set.EventMap.setdefault(evt, [])
		if func_list:
			nav = set.navcore
			if nav is None:
				return
			cur_ref = nav.getCurrentlyPlayingServiceOrGroup()
			current_service = nav.getCurrentService()
			current_service_str = current_service and hasattr(current_service, "getPtrString") and current_service.getPtrString()
			old_service_running = bool(set.oldRef and cur_ref and cur_ref == set.oldRef and set.oldServiceStr and set.oldServiceStr == current_service_str)
			if not old_service_running and set.oldServiceStr:
				set.oldServiceStr = None
				set.oldRef = None
			ssize = min(set.InfoBarStackSize, len(set.InfoBarStack))
			stack = set.InfoBarStack
			for func in tuple(func_list):
				if (func[0] or  # let pass all events to screens not derived from InfoBarBase
					(not old_service_running and ssize > 0 and stack[ssize - 1] == func[1]) or # let pass events from currently running service just to current active screen (derived from InfoBarBase)
					(old_service_running and ssize > 1 and stack[ssize - 2] == func[1])): # let pass events from old running service just to previous active screen (derived from InfoBarBase)
					_safeCallback(func[2])

	@staticmethod
	def setActiveInfoBar(infobar, old_service, old_ref):
		set = ServiceEventTracker
		set.oldRef = old_ref
		set.oldServiceStr = old_service and hasattr(old_service, "getPtrString") and old_service.getPtrString()
		assert infobar not in set.InfoBarStack, "FATAL: Infobar '" + str(infobar) + "' is already active!"
		set.InfoBarStack.append(infobar)
		set.InfoBarStackSize += 1
#		print "ServiceEventTracker set active '" + str(infobar) + "'"

	@staticmethod
	def popActiveInfoBar():
		set = ServiceEventTracker
		stack = set.InfoBarStack
		if set.InfoBarStackSize:
			nav = set.navcore
			set.InfoBarStackSize -= 1
			del stack[set.InfoBarStackSize]
			old_service = nav and nav.getCurrentService()
			set.oldServiceStr = old_service and hasattr(old_service, "getPtrString") and old_service.getPtrString()
			set.oldRef = nav and nav.getCurrentlyPlayingServiceOrGroup()
#			if set.InfoBarStackSize:
#				print "ServiceEventTracker reset active '" + str(stack[set.InfoBarStackSize-1]) + "'"

	def __init__(self, screen, eventmap):
		self.__screen = screen
		self.__eventmap = eventmap
		self.__passall = not isinstance(screen, InfoBarBase) # let pass all events to screens not derived from InfoBarBase
		EventMap = ServiceEventTracker.EventMap
		if not len(EventMap):
			screen.session.nav.event.append(ServiceEventTracker.event)
			ServiceEventTracker.navcore = screen.session.nav
		EventMap = EventMap.setdefault
		for x in eventmap.items():
			EventMap(x[0], []).append((self.__passall, screen, x[1]))
		screen.onClose.append(self.__del_event)

	def __del_event(self):
		EventMap = ServiceEventTracker.EventMap.setdefault
		for x in self.__eventmap.items():
			entry = (self.__passall, self.__screen, x[1])
			if entry in EventMap(x[0], []):
				EventMap(x[0], []).remove(entry)
