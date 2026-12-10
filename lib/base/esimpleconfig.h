#ifndef __lib_esimpleconfig_h_
#define __lib_esimpleconfig_h_

#include <string>

// Simple configuration reader that does not depend on Python. It can be called
// outside the UI thread; callers must serialize concurrent access.
namespace eSimpleConfig
{
	std::string getString(const char *key, const char* defaultvalue = "");
	int getInt(const char *key, int defaultvalue = 0);
	bool getBool(const char *key, bool defaultvalue = true);
}

#endif // __lib_esimpleconfig_h_
