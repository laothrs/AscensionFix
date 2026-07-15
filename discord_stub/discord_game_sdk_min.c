/*
 * Freestanding stub: no CRT. File exists + exports resolve,
 * DiscordCreate reports Discord is not running.
 */

#ifdef _WIN32
#define DLL_EXPORT __declspec(dllexport)
#define API __cdecl
#else
#define DLL_EXPORT
#define API
#endif

enum { DiscordResult_NotRunning = 27 };

DLL_EXPORT int API DiscordCreate(unsigned version, void *params, void **result) {
  (void)version;
  (void)params;
  if (result) *result = 0;
  return DiscordResult_NotRunning;
}

DLL_EXPORT int API DiscordVersion(int unused, int *out) {
  (void)unused;
  if (out) {
    out[0] = 0;
    out[1] = 0;
    out[2] = 3;
  }
  return 0;
}

#ifdef _WIN32
int __stdcall DllMain(void *module, unsigned long reason, void *reserved) {
  (void)module;
  (void)reason;
  (void)reserved;
  return 1;
}
#endif
