from Components.Converter.Converter import Converter
from Components.Converter.Poll import Poll
from Components.Element import cached
from enigma import eEPGCache
from Components.Converter.genre import getGenreStringSub


class EventInfo(Converter, Poll):
    """OpenATV-compatible event information tokens used by common skins."""

    NOW_NAME = 0
    FULL_DESCRIPTION = 1
    NEXT_NAME = 2
    NEXT_DESCRIPTION = 3
    GENRE = 4

    def __init__(self, type):
        Converter.__init__(self, type)
        Poll.__init__(self)
        tokens = {
            "NowName": self.NOW_NAME,
            "FullDescription": self.FULL_DESCRIPTION,
            "NextName": self.NEXT_NAME,
            "NextDescription": self.NEXT_DESCRIPTION,
            "Genre": self.GENRE,
        }
        if type not in tokens:
            raise ValueError("Unsupported EventInfo token: %s" % type)
        self.type = tokens[type]
        self.epgCache = eEPGCache.getInstance()

    def changed(self, what):
        Converter.changed(self, what)

    def getNextEvent(self):
        service = getattr(self.source, "service", None)
        if service is None or self.epgCache is None:
            return None
        try:
            events = self.epgCache.lookupEvent(
                ["ITSECX", (service.toString(), 1, -1, 1440)]
            )
            return events[1] if events and len(events) > 1 else None
        except Exception:
            return None

    @cached
    def getText(self):
        event = getattr(self.source, "event", None)
        if self.type == self.NOW_NAME:
            return event.getEventName() if event else ""
        if self.type == self.FULL_DESCRIPTION:
            if not event:
                return ""
            short = event.getShortDescription() or ""
            extended = event.getExtendedDescription() or ""
            if short and extended and short[:20] == extended[:20]:
                return extended
            return "\n".join(x for x in (short, extended) if x)
        if self.type == self.GENRE:
            if not event:
                return ""
            try:
                genre = event.getGenreData()
                return getGenreStringSub(genre.getLevel1(), genre.getLevel2()) if genre else ""
            except Exception:
                return ""
        nextEvent = self.getNextEvent()
        if not nextEvent:
            return ""
        if self.type == self.NEXT_NAME:
            return nextEvent[1] or ""
        if self.type == self.NEXT_DESCRIPTION:
            short = nextEvent[2] or ""
            extended = nextEvent[3] or ""
            if short and extended and short[:20] == extended[:20]:
                return extended
            return "\n".join(x for x in (short, extended) if x)
        return ""

    text = property(getText)
