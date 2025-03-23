/* Public source maintenance note. */
#ifndef HOSTSIM_PRINTF_H
#define HOSTSIM_PRINTF_H
/* Simulation-only interception. The original repository is never rewritten. */
#include <stdio.h>
#include <stdarg.h>
#include <wchar.h>
#include <stdint.h>
int HostSim_Printf(const char *format, ...) __attribute__((format(printf,1,2)));
int HostSim_VPrintf(const char *format, va_list args);
int HostSim_FPrintf(FILE *stream, const char *format, ...) __attribute__((format(printf,2,3)));
int HostSim_VFPrintf(FILE *stream, const char *format, va_list args);
int HostSim_Puts(const char *text);
int HostSim_Putchar(int value);
int HostSim_FPuts(const char *text, FILE *stream);
int HostSim_FPutc(int value, FILE *stream);
#if defined(_WIN32)
#define HOSTSIM_EXPORT __declspec(dllexport)
#else
#define HOSTSIM_EXPORT __attribute__((visibility("default")))
#endif
HOSTSIM_EXPORT int HostV2_SetPrintfLog(const wchar_t *path);
HOSTSIM_EXPORT int HostV2_ClosePrintfLog(void);
HOSTSIM_EXPORT int HostV2_SetPrintfTime(uint32_t time_ms);
#ifndef HOSTSIM_PRINTF_IMPLEMENTATION
#define printf HostSim_Printf
#define vprintf HostSim_VPrintf
#define fprintf HostSim_FPrintf
#define vfprintf HostSim_VFPrintf
#define puts HostSim_Puts
#define putchar HostSim_Putchar
#define fputs HostSim_FPuts
#define fputc HostSim_FPutc
#endif
#endif
