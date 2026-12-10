# OpenATV-style graphical EPG grid, adapted to the OpenPLi EPG list API.

from time import time

from Components.EpgList import EPGList, EPG_TYPE_MULTI, EPG_TYPE_GRAPH
from Components.MultiContent import MultiContentEntryText
from enigma import eRect, gFont, RT_HALIGN_LEFT, RT_VALIGN_CENTER
from ServiceReference import ServiceReference
from Tools.Alternatives import CompareWithAlternatives
from skin import applySkinFactor


class EPGListGrid(EPGList):
    """Graphical timeline EPG list using the existing Python MultiContent renderer."""

    def __init__(self, selChangedCB=None, timer=None, time_epoch=180):
        EPGList.__init__(self, type=EPG_TYPE_MULTI, selChangedCB=selChangedCB, timer=timer)
        self.type = EPG_TYPE_GRAPH
        self.l.setBuildFunc(self.buildGraphEntry)
        self.l.setFont(0, gFont("Regular", applySkinFactor(20)))
        self.l.setFont(1, gFont("Regular", applySkinFactor(17)))
        self.serviceList = []
        self.time_epoch = max(30, int(time_epoch))
        self.time_base = int(time() // 900) * 900
        self.service_width = applySkinFactor(250)
        self.cur_service = None
        self.cur_event = None
        self.listWidth = 0
        self.listHeight = 0
        self.itemHeight = applySkinFactor(54)
        self.foreColor = 0xffffff
        self.backColor = 0x263746
        self.backColorSelected = 0x426b91
        self.backColorNow = 0x245d4a
        self.backColorRecord = 0x8c3030
        self.backColorGridLine = 0x405365
        self.backColorNowLine = 0xe0b040
        self._focus_time = None

    def postWidgetCreate(self, instance):
        instance.setWrapAround(True)
        instance.selectionChanged.get().append(self.serviceChanged)
        instance.setContent(self.l)
        self.l.setSelectionClip(eRect(0, 0, 0, 0), False)

    def preWidgetRemove(self, instance):
        instance.selectionChanged.get().remove(self.serviceChanged)
        instance.setContent(None)

    def recalcEntrySize(self):
        if self.instance is not None:
            size = self.instance.size()
            self.listWidth = size.width()
            self.listHeight = size.height()
            self.itemHeight = self.l.getItemSize().height()

    def buildGraphEntry(self, service, service_name, events):
        if self.instance is not None:
            self.recalcEntrySize()
        item_size = self.l.getItemSize()
        width = self.listWidth or item_size.width()
        height = self.itemHeight or item_size.height()
        service_width = min(self.service_width, max(width // 2, 1))
        event_width = max(width - service_width, 1)
        selected_row = self.l.getCurrentSelection()
        selected = selected_row is not None and selected_row[0] == service
        service_bg = self.backColorSelected if selected else self.backColor
        result = [None]
        result.append(MultiContentEntryText(
            pos=(0, 0), size=(service_width, height), font=0,
            flags=RT_HALIGN_LEFT | RT_VALIGN_CENTER, text=service_name or "",
            color=self.foreColor, color_sel=self.foreColor,
            backcolor=service_bg, backcolor_sel=service_bg))
        result.append(MultiContentEntryText(
            pos=(service_width, 0), size=(event_width, height), font=1,
            flags=RT_HALIGN_LEFT | RT_VALIGN_CENTER, text="",
            color=self.foreColor, color_sel=self.foreColor,
            backcolor=self.backColor, backcolor_sel=self.backColorSelected))

        start = self.time_base
        end = start + self.time_epoch * 60
        now = time()

        for index, event in enumerate(events or ()):
            event_id, title, begin, duration = event[:4]
            event_end = begin + duration
            if event_end <= start or begin >= end or duration <= 0:
                continue
            clipped_start = max(begin, start)
            clipped_end = min(event_end, end)
            x = service_width + int((clipped_start - start) * event_width / (end - start))
            right = service_width + int((clipped_end - start) * event_width / (end - start))
            event_w = max(1, right - x)
            clock_types = self.getClockTypesForEntry(service, event_id, begin, duration)
            if clock_types and any(clock_type in (2, 12) for clock_type in clock_types):
                background = self.backColorRecord
            else:
                background = self.backColorNow if begin <= now < event_end else self.backColor
            if selected and self.cur_event == index:
                background = self.backColorSelected
            result.append(MultiContentEntryText(
                pos=(x, 1), size=(event_w, max(1, height - 2)), font=1,
                flags=RT_HALIGN_LEFT | RT_VALIGN_CENTER, text=title or "",
                color=self.foreColor, color_sel=self.foreColor,
                backcolor=background, backcolor_sel=background))

        # Draw time markers last so event blocks do not cover the grid.
        marker = ((start // 3600) + 1) * 3600
        while marker < end:
            x = service_width + int((marker - start) * event_width / (end - start))
            result.append(MultiContentEntryText(
                pos=(x, 0), size=(1, height), font=1, text="",
                color=self.foreColor, color_sel=self.foreColor,
                backcolor=self.backColorGridLine, backcolor_sel=self.backColorGridLine))
            marker += 3600
        if start <= now < end:
            x = service_width + int((now - start) * event_width / (end - start))
            result.append(MultiContentEntryText(
                pos=(x, 0), size=(2, height), font=1, text="",
                color=self.foreColor, color_sel=self.foreColor,
                backcolor=self.backColorNowLine, backcolor_sel=self.backColorNowLine))
        return result

    def fillGraphEPG(self, services, stime=None, getnow=False):
        if getnow:
            stime = int(time())
        if stime is not None:
            self.time_base = int(stime)
        old_row = self.l.getCurrentSelection() if self.list else None
        old_service = old_row[0] if old_row else None
        if services is not None:
            self.serviceList = list(services)

        query = ["XRnITBD"]
        for service in self.serviceList:
            query.append((service.ref.toString(), 0, self.time_base, self.time_epoch))
        epg_data = self.queryEPG(query)

        by_service = {}
        for row in epg_data:
            if len(row) < 6:
                continue
            refstr, service_name = row[0], row[1]
            by_service.setdefault(refstr, [service_name, []])[1].append(
                (row[2], row[3], row[4], row[5]))

        self.list = []
        for service in self.serviceList:
            refstr = service.ref.toString()
            data = by_service.get(refstr)
            if data:
                self.list.append((refstr, data[0] or service.getServiceName(), data[1]))
            else:
                self.list.append((refstr, service.getServiceName(), None))

        self.cur_service = None
        self.cur_event = None
        self.l.setList(self.list)
        if self.instance is not None and self.list:
            target = 0
            if old_service is not None:
                for index, row in enumerate(self.list):
                    if CompareWithAlternatives(row[0], old_service):
                        target = index
                        break
            self.instance.moveSelectionTo(target)
        self.serviceChanged()

    def serviceChanged(self):
        row = self.l.getCurrentSelection()
        self.cur_service = row
        self.cur_event = None
        focus_time = self._focus_time
        self._focus_time = None
        if row and row[2]:
            now = time()
            page_end = self.time_base + self.time_epoch * 60
            if focus_time is None:
                focus_time = now if self.time_base <= now < page_end else self.time_base
            for index, event in enumerate(row[2]):
                if event[2] <= focus_time < event[2] + event[3]:
                    self.cur_event = index
                    break
            if self.cur_event is None:
                for index, event in enumerate(row[2]):
                    if event[2] >= focus_time:
                        self.cur_event = index
                        break
            if self.cur_event is None:
                self.cur_event = len(row[2]) - 1
        self.selectionChanged()
        if self.instance is not None:
            self.instance.invalidate()

    def getCurrent(self):
        row = self.l.getCurrentSelection()
        if row is None:
            return None, None
        service = ServiceReference(row[0])
        events = row[2]
        if not events or self.cur_event is None or self.cur_event >= len(events):
            return None, service
        return self.getEventFromId(service, events[self.cur_event][0]), service

    def getCurrentChangeCount(self):
        return 0

    def moveToService(self, serviceref):
        if not serviceref:
            return
        if hasattr(serviceref, "ref"):
            serviceref = serviceref.ref
        refstr = serviceref.toString() if hasattr(serviceref, "toString") else str(serviceref)
        for index, row in enumerate(self.list):
            if CompareWithAlternatives(row[0], refstr):
                if self.instance is not None:
                    self.instance.moveSelectionTo(index)
                return

    def moveEvent(self, direction):
        row = self.l.getCurrentSelection()
        if row is None or not row[2] or direction == 0:
            return
        direction = -1 if direction < 0 else 1
        next_index = (self.cur_event if self.cur_event is not None else 0) + direction
        if 0 <= next_index < len(row[2]):
            self.cur_event = next_index
            self.selectionChanged()
            if self.instance is not None:
                self.instance.invalidate()
            return
        self.movePage(direction)

    def movePage(self, direction):
        if not direction:
            return
        direction = -1 if direction < 0 else 1
        self.time_base += self.time_epoch * 60 * direction
        self._focus_time = self.time_base if direction > 0 else self.time_base + self.time_epoch * 60
        self.fillGraphEPG(None)

    def setEpoch(self, epoch):
        self.time_epoch = max(30, int(epoch))
        self._focus_time = self.time_base
        self.fillGraphEPG(None)

    def getTimeBase(self):
        return self.time_base

    def getTimeEpoch(self):
        return self.time_epoch

    def getSelectionRight(self):
        return self.listWidth
