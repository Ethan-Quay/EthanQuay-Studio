/* Public source maintenance note. */
/* Host-only stdout/stderr sink. Original printf bytes and return values are preserved. */
#include "host_printf.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
static FILE *ethan_printf_file;
static FILE *quehuating_printf_index;
static uint32_t qht_printf_time_ms;

static FILE *open_wide_append(const wchar_t *path) {
#if defined(_WIN32)
    return _wfopen(path, L"ab");
#else
    size_t length;
    char *narrow;
    FILE *stream;
    if (!path) return NULL;
    length = wcstombs(NULL, path, 0);
    if (length == (size_t)-1) return NULL;
    narrow = calloc(length + 1, sizeof(char));
    if (!narrow) return NULL;
    if (wcstombs(narrow, path, length + 1) == (size_t)-1) {
        free(narrow);
        return NULL;
    }
    stream = fopen(narrow, "ab");
    free(narrow);
    return stream;
#endif
}

static long long file_offset(FILE *stream) {
#if defined(_WIN32)
    return _ftelli64(stream);
#else
    long offset = ftell(stream);
    return offset < 0 ? -1 : (long long)offset;
#endif
}
int HostV2_ClosePrintfLog(void) {
    int result=0;
    if(ethan_printf_file) { if(fclose(ethan_printf_file)!=0)result=-1; ethan_printf_file=NULL; }
    if(quehuating_printf_index) { if(fclose(quehuating_printf_index)!=0)result=-1; quehuating_printf_index=NULL; }
    return result;
}
int HostV2_SetPrintfLog(const wchar_t *path) {
    FILE *next,*index;
    wchar_t *index_path;
    size_t length;
    if(!path || !*path) return -1;
    length=wcslen(path);index_path=calloc(length+13,sizeof(wchar_t));
    if(!index_path)return -2;
    wcscpy(index_path,path);wcscat(index_path,L".index.jsonl");
    next=open_wide_append(path);index=open_wide_append(index_path);free(index_path);
    if(!next || !index) { if(next)fclose(next);if(index)fclose(index);return -3; }
    setvbuf(next,NULL,_IONBF,0);setvbuf(index,NULL,_IONBF,0);
    HostV2_ClosePrintfLog();ethan_printf_file=next;quehuating_printf_index=index;qht_printf_time_ms=0;
    return 0;
}
int HostV2_SetPrintfTime(uint32_t time_ms) { qht_printf_time_ms=time_ms;return 0; }
static FILE *sink(FILE *stream) {
    return ethan_printf_file && (stream==stdout || stream==stderr)?ethan_printf_file:stream;
}
static void record(FILE *target,FILE *original,long long before) {
    long long after;
    if(target!=ethan_printf_file)return;
    fflush(target);after=file_offset(target);
    if(quehuating_printf_index && before>=0 && after>before) {
        fprintf(quehuating_printf_index,"{\"time_ms\":%lu,\"offset\":%lld,\"bytes\":%lld,\"stream\":\"%s\"}\n",
                (unsigned long)qht_printf_time_ms,before,after-before,original==stderr?"stderr":"stdout");
        fflush(quehuating_printf_index);
    }
}
int HostSim_VFPrintf(FILE *stream,const char *format,va_list args) {
    FILE *target=sink(stream);int result;long long before;
    if(!target || !format) { errno=EINVAL;return -1; }
    before=target==ethan_printf_file?file_offset(target):-1;
    result=vfprintf(target,format,args);record(target,stream,before);return result;
}
int HostSim_FPrintf(FILE *stream,const char *format,...) {
    va_list args;int result;va_start(args,format);result=HostSim_VFPrintf(stream,format,args);va_end(args);return result;
}
int HostSim_Printf(const char *format,...) {
    va_list args;int result;va_start(args,format);result=HostSim_VFPrintf(stdout,format,args);va_end(args);return result;
}
int HostSim_VPrintf(const char *format,va_list args) { return HostSim_VFPrintf(stdout,format,args); }
int HostSim_FPuts(const char *text,FILE *stream) {
    FILE *target=sink(stream);int result;long long before;
    if(!target || !text) { errno=EINVAL;return EOF; }
    before=target==ethan_printf_file?file_offset(target):-1;
    result=fputs(text,target);record(target,stream,before);return result;
}
int HostSim_Puts(const char *text) {
    if(HostSim_FPuts(text,stdout)==EOF)return EOF;
    return HostSim_FPutc('\n',stdout)==EOF?EOF:0;
}
int HostSim_FPutc(int value,FILE *stream) {
    FILE *target=sink(stream);int result;long long before;
    if(!target) { errno=EINVAL;return EOF; }
    before=target==ethan_printf_file?file_offset(target):-1;
    result=fputc(value,target);record(target,stream,before);return result;
}
int HostSim_Putchar(int value) { return HostSim_FPutc(value,stdout); }
