#ifndef ENGINE_H
#define ENGINE_H

#ifdef __cplusplus
extern "C" {
#endif

__declspec(dllexport) int engine_init(void);
__declspec(dllexport) void engine_shutdown(void);
__declspec(dllexport) const char* engine_version(void);

#ifdef __cplusplus
}
#endif

#endif