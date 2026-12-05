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
            type, self.fix = type.split(';')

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

    def _fix_space(self, string, hour):
        # Add/remove leading space according to the ;Proportional / ;NoSpace
        # suffix. Kept as a method so both the single-value and tuple paths
        # can use it consistently.
        if "Proportional" in self.fix and hour < 10:
            return " " + string
        if "NoSpace" in self.fix:
            return string.lstrip(' ')
        return string

    @cached
    def getText(self):
        time = self.source.time
        if time is None:
            return ""

        # Handle tuple input from EventTime Times.
        # Each timestamp is formatted separately and joined.
        if isinstance(time, tuple):
            results = []

            for timestamp in time:
                try:
                    tm = localtime(timestamp)
                except (OverflowError, OSError, ValueError, TypeError):
                    results.append("OVFL")
                    continue

                if self.type == self.FORMAT:
                    result = strftime(self.fmt_string, tm)
                elif self.type == self.WITH_SECONDS:
                    result = "%2d:%02d:%02d" % (
                        tm.tm_hour, tm.tm_min, tm.tm_sec
                    )
                else:
                    result = "%2d:%02d" % (
                        tm.tm_hour, tm.tm_min
                    )

                if self.fix:
                    result = self._fix_space(result, tm.tm_hour)

                results.append(result)

            return " - ".join(results)

        # handle durations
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

        try:
            t = localtime(time)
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
            return "???"

        return strftime(d, t)

    text = property(getText)
