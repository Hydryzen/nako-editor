/* Exportación de símbolos: Windows (dllexport) y Android/Linux (visibilidad). */
#ifndef NAKO_EXPORT_H
#define NAKO_EXPORT_H

#ifdef _WIN32
#define NAKO_API __declspec(dllexport)
#else
#define NAKO_API __attribute__((visibility("default")))
#endif

#endif
