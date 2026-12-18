/*
 * YBU AutoLogin — 原生轻量守护进程（Windows x64）
 *
 * 设计目标：后台常驻时尽量少占内存。不链接 C 运行时，不使用堆管理库，
 * 所有缓冲区预先静态分配；每轮巡检结束归还临时工作集。
 * 仅依赖系统 DLL：kernel32 / ws2_32 / wlanapi / crypt32 / iphlpapi。
 *
 * 构建与测试见 tools/build_native.ps1。明文密码只在内存中短暂存在，
 * 配置文件与日志永不写入密码或完整登录 URL。
 */
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#define WIN32_LEAN_AND_MEAN
#define WINVER 0x0A00
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <wlanapi.h>
#include <wincrypt.h>
#include <iphlpapi.h>
#include <iptypes.h>

#define APP_VERSION "2.1.0"
#define TASK_MUTEX L"Local\\YBU_AutoLogin_Watcher_v1"
#define MAX_PATH_W 1024
#define LOG_LIMIT 1000000

/* Windows headers declare these; freestanding libc helpers for compiler-emitted calls. */
void *memcpy(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst; const unsigned char *s = (const unsigned char *)src;
    while (n--) *d++ = *s++;
    return dst;
}
void *memset(void *dst, int c, size_t n) {
    unsigned char *d = (unsigned char *)dst; while (n--) *d++ = (unsigned char)c; return dst;
}
int memcmp(const void *a, const void *b, size_t n) {
    const unsigned char *x = (const unsigned char *)a, *y = (const unsigned char *)b;
    while (n--) { if (*x != *y) return (int)*x - (int)*y; x++; y++; }
    return 0;
}
static void secure_zero(void *p, size_t n) {
    volatile unsigned char *d = (volatile unsigned char *)p;
    while (n--) *d++ = 0;
}

typedef unsigned long long u64;
typedef unsigned int u32;
typedef unsigned short u16;

/* ---------------------------------------------------------------------- */
/* Tiny freestanding formatter. No heap, no stdio.                        */
/* ---------------------------------------------------------------------- */
typedef struct { char *p; u32 len, cap; int overflow; } Buf;
static void buf_init(Buf *b, char *p, u32 cap) { b->p = p; b->len = 0; b->cap = cap; b->overflow = 0; if (cap) p[0] = 0; }
static void buf_need(Buf *b, u32 n) { if (b->overflow) return; if (b->len + n + 1 > b->cap) { b->overflow = 1; return; } }
static void b_ch(Buf *b, char c) { buf_need(b, 1); if (!b->overflow) { b->p[b->len++] = c; b->p[b->len] = 0; } }
static void b_n(Buf *b, const char *s, u32 n) { buf_need(b, n); if (!b->overflow) { memcpy(b->p + b->len, s, n); b->len += n; b->p[b->len] = 0; } }
static void b_s(Buf *b, const char *s) { if (!s) s = ""; u32 n = 0; while (s[n]) n++; b_n(b, s, n); }
static void b_u64(Buf *b, u64 v) { char t[24]; int n = 0; do { t[n++] = (char)('0' + v % 10); v /= 10; } while (v); while (n--) b_ch(b, t[n]); }
static void b_i64(Buf *b, long long v) { if (v < 0) { b_ch(b, '-'); b_u64(b, (u64)(-(v + 1)) + 1); } else b_u64(b, (u64)v); }
static void b_x64(Buf *b, u64 v, int upper) { const char *d = upper ? "0123456789ABCDEF" : "0123456789abcdef"; char t[24]; int n = 0; do { t[n++] = d[v & 15]; v >>= 4; } while (v); while (n--) b_ch(b, t[n]); }
static void b_hex2(Buf *b, unsigned v, int upper) { const char *d = upper ? "0123456789ABCDEF" : "0123456789abcdef"; b_ch(b, d[(v >> 4) & 15]); b_ch(b, d[v & 15]); }
static void b_pad(Buf *b, u64 v, int base, int width, char pad, int upper) {
    const char *d = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    char t[24]; int n = 0;
    do { t[n++] = d[v % (u64)base]; v /= (u64)base; } while (v);
    while (width > n) { b_ch(b, pad); width--; }
    while (n--) b_ch(b, t[n]);
}

static void b_printf(Buf *b, const char *fmt, ...) {
    __builtin_va_list ap; __builtin_va_start(ap, fmt);
    while (*fmt) {
        if (*fmt != '%') { b_ch(b, *fmt++); continue; }
        fmt++; int width = 0, zero = 0, ll = 0;
        if (*fmt == '0') { zero = 1; fmt++; }
        while (*fmt >= '0' && *fmt <= '9') { width = width * 10 + (*fmt - '0'); fmt++; }
        while (*fmt == 'l') { ll++; fmt++; }
        char c = *fmt++;
        if (c == 's') b_s(b, __builtin_va_arg(ap, const char *));
        else if (c == 'd') {
            long long v = ll >= 2 ? __builtin_va_arg(ap, long long) : (long long)__builtin_va_arg(ap, int);
            if (v < 0) { b_ch(b, '-'); b_pad(b, (u64)(-(v + 1)) + 1, 10, width > 0 ? width - 1 : 0, '0', 0); }
            else b_pad(b, (u64)v, 10, width, zero ? '0' : ' ', 0);
        }
        else if (c == 'u') { u64 v = ll >= 2 ? __builtin_va_arg(ap, u64) : (u64)__builtin_va_arg(ap, unsigned int); b_pad(b, v, 10, width, zero ? '0' : ' ', 0); }
        else if (c == 'x') { u64 v = ll ? __builtin_va_arg(ap, u64) : (u64)__builtin_va_arg(ap, unsigned int); b_pad(b, v, 16, width, zero ? '0' : ' ', 0); }
        else if (c == 'X') { u64 v = ll ? __builtin_va_arg(ap, u64) : (u64)__builtin_va_arg(ap, unsigned int); b_pad(b, v, 16, width, zero ? '0' : ' ', 1); }
        else if (c == 'c') b_ch(b, (char)__builtin_va_arg(ap, int));
        else if (c == '%') b_ch(b, '%');
        else { b_ch(b, '%'); b_ch(b, c); }
    }
    __builtin_va_end(ap);
}
static u32 c_strlen(const char *s) { u32 n = 0; if (s) while (s[n]) n++; return n; }
static int c_strcmp(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return (int)(unsigned char)*a - (int)(unsigned char)*b; }
static int c_strncmp(const char *a, const char *b, u32 n) { while (n && *a && *a == *b) { a++; b++; n--; } return n ? (int)(unsigned char)*a - (int)(unsigned char)*b : 0; }
static int c_streq(const char *a, const char *b) { return c_strcmp(a, b) == 0; }
static char ascii_lower(char c) { return (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c; }
static int starts_with_ci(const char *s, const char *prefix) {
    while (*prefix) { if (!*s || ascii_lower(*s) != ascii_lower(*prefix)) return 0; s++; prefix++; }
    return 1;
}
static void c_strcpy_s(char *dst, u32 cap, const char *src) { if (!cap) return; u32 i = 0; if (src) for (; src[i] && i + 1 < cap; i++) dst[i] = src[i]; dst[i] = 0; }
static u32 w_strlen(const WCHAR *s) { u32 n = 0; if (s) while (s[n]) n++; return n; }
static void w_copy(WCHAR *dst, u32 cap, const WCHAR *src) { if (!cap) return; u32 i = 0; if (src) for (; src[i] && i + 1 < cap; i++) dst[i] = src[i]; dst[i] = 0; }

/* ---------------------------------------------------------------------- */
/* Persistent configuration, paths and buffers.                           */
/* ---------------------------------------------------------------------- */
typedef struct {
    char ssid[65];
    char portal_host[256];
    char login_method[16];
    char js_version[16];
    char username[129];
    char dpapi_token[3072];
    int eportal_port;
    int poll_seconds;
    int http_timeout_seconds;
    int backoff[8];
    int backoff_count;
    int bad_password_retry_seconds;
} Config;
static Config g_cfg;
static char g_password[1025];
static int g_password_len = 0;
static char g_parse_error[256];
static GUID g_wlan_guid;
static int g_has_wlan_guid = 0;
static int g_wsa_ready = 0;
static HANDLE g_mutex = 0;
static WCHAR g_dir[MAX_PATH_W];
static WCHAR g_cfg_path[MAX_PATH_W], g_state_path[MAX_PATH_W], g_state_tmp[MAX_PATH_W];
static WCHAR g_log_dir[MAX_PATH_W], g_log_path[MAX_PATH_W];
static char g_filebuf[32768];
static char g_unquote[16384];
static char g_body[16384];
static char g_sendbuf[8192];
static char g_recvbuf[16384];
static char g_pathbuf[8192];
static char g_secret_path[8192];
static char g_url_user[512], g_url_pass[4096];
static char g_err[256];
static char g_desc[900];

/* ---------------------------------------------------------------------- */
/* Clocks and local time.                                                 */
/* ---------------------------------------------------------------------- */
static u64 epoch_ms(void) {
    FILETIME ft; GetSystemTimeAsFileTime(&ft);
    u64 t = ((u64)ft.dwHighDateTime << 32) | ft.dwLowDateTime;
    return t / 10000ULL - 11644473600000ULL;
}
static u64 epoch_sec(void) { return epoch_ms() / 1000ULL; }
static u64 monotonic_ms(void) { return GetTickCount64(); }
static void fmt_epoch_local(u64 epoch, char out[20]) {
    u64 ftv = (epoch + 11644473600ULL) * 10000000ULL;
    FILETIME ft; ft.dwLowDateTime = (DWORD)ftv; ft.dwHighDateTime = (DWORD)(ftv >> 32);
    SYSTEMTIME utc, loc; FileTimeToSystemTime(&ft, &utc);
    if (!SystemTimeToTzSpecificLocalTime(0, &utc, &loc)) loc = utc;
    Buf b; buf_init(&b, out, 20);
    b_printf(&b, "%04u-%02u-%02u %02u:%02u:%02u", loc.wYear, loc.wMonth, loc.wDay, loc.wHour, loc.wMinute, loc.wSecond);
}
static void now_local(char out[20]) { fmt_epoch_local(epoch_sec(), out); }
static void sleep_ms(u32 ms) { Sleep(ms); }

/* ---------------------------------------------------------------------- */
/* UTF-8 JSON helpers.                                                    */
/* ---------------------------------------------------------------------- */
static int hexval(char c) { if (c >= '0' && c <= '9') return c - '0'; if (c >= 'a' && c <= 'f') return c - 'a' + 10; if (c >= 'A' && c <= 'F') return c - 'A' + 10; return -1; }
static void b_json_escape(Buf *b, const char *s) {
    const unsigned char *p = (const unsigned char *)(s ? s : "");
    for (; *p; p++) {
        unsigned char c = *p;
        if (c == '"') b_n(b, "\\\"", 2);
        else if (c == '\\') b_n(b, "\\\\", 2);
        else if (c == '\n') b_n(b, "\\n", 2);
        else if (c == '\r') b_n(b, "\\r", 2);
        else if (c == '\t') b_n(b, "\\t", 2);
        else if (c < 0x20) { b_printf(b, "\\u%04x", c); }
        else b_ch(b, (char)c);
    }
}
static void json_quote(Buf *b, const char *s) { b_ch(b, '"'); b_json_escape(b, s); b_ch(b, '"'); }

typedef struct { const char *p, *end; int depth; } JP;
static void jskip(JP *j) { while (j->p < j->end && (*j->p == ' ' || *j->p == '\r' || *j->p == '\n' || *j->p == '\t')) j->p++; }
static int jhex4(JP *j, unsigned *out) {
    if (j->end - j->p < 4) return 0; unsigned v = 0;
    for (int i = 0; i < 4; i++) { int h = hexval(j->p[i]); if (h < 0) return 0; v = (v << 4) | (unsigned)h; }
    j->p += 4; *out = v; return 1;
}
static int utf8_emit(Buf *b, unsigned cp) {
    if (cp <= 0x7f) b_ch(b, (char)cp);
    else if (cp <= 0x7ff) { b_ch(b, (char)(0xc0 | (cp >> 6))); b_ch(b, (char)(0x80 | (cp & 63))); }
    else if (cp <= 0xffff) { b_ch(b, (char)(0xe0 | (cp >> 12))); b_ch(b, (char)(0x80 | ((cp >> 6) & 63))); b_ch(b, (char)(0x80 | (cp & 63))); }
    else if (cp <= 0x10ffff) { b_ch(b, (char)(0xf0 | (cp >> 18))); b_ch(b, (char)(0x80 | ((cp >> 12) & 63))); b_ch(b, (char)(0x80 | ((cp >> 6) & 63))); b_ch(b, (char)(0x80 | (cp & 63))); }
    else return 0;
    return !b->overflow;
}
/* Parse a JSON string into out as UTF-8. */
static int jstring(JP *j, char *out, u32 cap) {
    jskip(j); if (j->p >= j->end || *j->p != '"') return 0; j->p++;
    Buf b; buf_init(&b, out, cap);
    while (j->p < j->end) {
        unsigned char c = (unsigned char)*j->p++;
        if (c == '"') return !b.overflow;
        if (c < 0x20) return 0;
        if (c != '\\') { if (c >= 0x80 || b.len + 2 > cap) { /* raw UTF-8 is copied verbatim */ } b_ch(&b, (char)c); continue; }
        if (j->p >= j->end) return 0; c = (unsigned char)*j->p++;
        if (c == '"' || c == '\\' || c == '/') b_ch(&b, (char)c);
        else if (c == 'b') b_ch(&b, '\b'); else if (c == 'f') b_ch(&b, '\f'); else if (c == 'n') b_ch(&b, '\n'); else if (c == 'r') b_ch(&b, '\r'); else if (c == 't') b_ch(&b, '\t');
        else if (c == 'u') {
            unsigned cp; if (!jhex4(j, &cp)) return 0;
            if (cp >= 0xd800 && cp <= 0xdbff) {
                if (j->end - j->p < 6 || j->p[0] != '\\' || j->p[1] != 'u') return 0; j->p += 2;
                unsigned lo; if (!jhex4(j, &lo) || lo < 0xdc00 || lo > 0xdfff) return 0;
                cp = 0x10000 + ((cp - 0xd800) << 10) + (lo - 0xdc00);
            } else if (cp >= 0xdc00 && cp <= 0xdfff) return 0;
            if (!utf8_emit(&b, cp)) return 0;
        } else return 0;
    }
    return 0;
}
static int jskip_value(JP *j) {
    jskip(j); if (j->p >= j->end || j->depth > 24) return 0;
    char c = *j->p;
    if (c == '"') { j->p++; while (j->p < j->end) { c = *j->p++; if (c == '\\') { if (j->p >= j->end) return 0; j->p++; } else if (c == '"') return 1; } return 0; }
    if (c == '{' || c == '[') {
        char close = c == '{' ? '}' : ']'; j->p++; j->depth++; jskip(j);
        if (j->p < j->end && *j->p == close) { j->p++; j->depth--; return 1; }
        for (;;) {
            if (c == '{') { if (!jstring(j, g_unquote, sizeof(g_unquote))) return 0; jskip(j); if (j->p >= j->end || *j->p++ != ':') return 0; }
            if (!jskip_value(j)) return 0; jskip(j); if (j->p >= j->end) return 0;
            char d = *j->p++; if (d == close) { j->depth--; return 1; } if (d != ',') return 0;
        }
    }
    const char *start = j->p;
    while (j->p < j->end && *j->p != ',' && *j->p != '}' && *j->p != ']' && *j->p != ' ' && *j->p != '\r' && *j->p != '\n' && *j->p != '\t') j->p++;
    return j->p > start;
}
static int jnumber_raw(JP *j, char *out, u32 cap) {
    jskip(j); u32 n = 0; const char *s = j->p;
    while (j->p < j->end && ((*j->p >= '0' && *j->p <= '9') || *j->p == '-') && n + 1 < cap) { out[n++] = *j->p++; }
    out[n] = 0; return n > 0 && j->p == s + n;
}
static int str_to_int(const char *s, int def) {
    if (!s || !*s) return def; int sign = 1; if (*s == '-') { sign = -1; s++; } if (!*s) return def;
    long long v = 0; while (*s) { if (*s < '0' || *s > '9') return def; v = v * 10 + (*s++ - '0'); if (v > 2147483647LL) return def; } return (int)(v * sign);
}

/* ---------------------------------------------------------------------- */
/* Config (only the fields the daemon needs, defaults match Python).      */
/* ---------------------------------------------------------------------- */
static void config_defaults(void) {
    memset(&g_cfg, 0, sizeof(g_cfg));
    c_strcpy_s(g_cfg.ssid, sizeof(g_cfg.ssid), "YBU");
    c_strcpy_s(g_cfg.portal_host, sizeof(g_cfg.portal_host), "10.10.252.1");
    c_strcpy_s(g_cfg.login_method, sizeof(g_cfg.login_method), "1");
    c_strcpy_s(g_cfg.js_version, sizeof(g_cfg.js_version), "3.1");
    g_cfg.eportal_port = 801; g_cfg.poll_seconds = 5; g_cfg.http_timeout_seconds = 6;
    g_cfg.bad_password_retry_seconds = 600;
    g_cfg.backoff[0] = 3; g_cfg.backoff[1] = 10; g_cfg.backoff[2] = 30; g_cfg.backoff[3] = 60; g_cfg.backoff[4] = 120; g_cfg.backoff_count = 5;
}
static int parse_int_array(JP *j, int *out, int maxn, int *count) {
    jskip(j); if (j->p >= j->end || *j->p++ != '[') return 0; int n = 0; jskip(j);
    if (j->p < j->end && *j->p == ']') { j->p++; *count = 0; return 1; }
    for (;;) {
        char num[24]; if (!jnumber_raw(j, num, sizeof(num))) return 0; if (n < maxn) out[n++] = str_to_int(num, 3);
        jskip(j); if (j->p >= j->end) return 0; if (*j->p == ']') { j->p++; *count = n; return 1; } if (*j->p++ != ',') return 0;
    }
}
static int parse_cfg_number(JP *j, int *dest) { char num[24]; if (!jnumber_raw(j, num, sizeof(num))) return 0; int v = str_to_int(num, -999999); if (v == -999999) return 0; *dest = v; return 1; }
static int parse_config_text(const char *raw, u32 len) {
    while (len && ((unsigned char)*raw == 0xef || (unsigned char)*raw == 0xbb || (unsigned char)*raw == 0xbf)) { raw++; len--; if (len == 1) break; }
    JP j = { raw, raw + len, 0 }; jskip(&j); if (j.p >= j.end || *j.p != '{') { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件格式不对（应为 JSON 对象）"); return 0; }
    j.p++;
    for (;;) {
        char key[80]; jskip(&j); if (j.p < j.end && *j.p == '}') { j.p++; break; }
        if (!jstring(&j, key, sizeof(key))) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件解析失败"); return 0; }
        jskip(&j); if (j.p >= j.end || *j.p++ != ':') { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件解析失败"); return 0; }
        jskip(&j); int ok = 1;
        if (c_streq(key, "ssid")) ok = (*j.p == '"') ? jstring(&j, g_cfg.ssid, sizeof(g_cfg.ssid)) : jskip_value(&j);
        else if (c_streq(key, "portal_host")) ok = (*j.p == '"') ? jstring(&j, g_cfg.portal_host, sizeof(g_cfg.portal_host)) : jskip_value(&j);
        else if (c_streq(key, "login_method")) ok = (*j.p == '"') ? jstring(&j, g_cfg.login_method, sizeof(g_cfg.login_method)) : jskip_value(&j);
        else if (c_streq(key, "js_version")) ok = (*j.p == '"') ? jstring(&j, g_cfg.js_version, sizeof(g_cfg.js_version)) : jskip_value(&j);
        else if (c_streq(key, "username")) ok = (*j.p == '"') ? jstring(&j, g_cfg.username, sizeof(g_cfg.username)) : jskip_value(&j);
        else if (c_streq(key, "password_dpapi")) ok = (*j.p == '"') ? jstring(&j, g_cfg.dpapi_token, sizeof(g_cfg.dpapi_token)) : jskip_value(&j);
        else if (c_streq(key, "eportal_port")) ok = parse_cfg_number(&j, &g_cfg.eportal_port);
        else if (c_streq(key, "poll_seconds")) ok = parse_cfg_number(&j, &g_cfg.poll_seconds);
        else if (c_streq(key, "http_timeout_seconds")) ok = parse_cfg_number(&j, &g_cfg.http_timeout_seconds);
        else if (c_streq(key, "bad_password_retry_seconds")) ok = parse_cfg_number(&j, &g_cfg.bad_password_retry_seconds);
        else if (c_streq(key, "offline_retry_backoff_seconds")) { int ar[8], ac = 0; ok = parse_int_array(&j, ar, 8, &ac); if (ok && ac > 0) { memcpy(g_cfg.backoff, ar, sizeof(int) * (u32)ac); g_cfg.backoff_count = ac; } }
        else ok = jskip_value(&j);
        if (!ok) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件解析失败"); return 0; }
        jskip(&j); if (j.p >= j.end) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件解析失败"); return 0; }
        if (*j.p == ',') { j.p++; continue; } if (*j.p == '}') { j.p++; break; }
        c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件解析失败"); return 0;
    }
    if (g_cfg.eportal_port < 1 || g_cfg.eportal_port > 65535) g_cfg.eportal_port = 801;
    if (g_cfg.poll_seconds < 1) g_cfg.poll_seconds = 1; if (g_cfg.poll_seconds > 3600) g_cfg.poll_seconds = 3600;
    if (g_cfg.http_timeout_seconds < 1) g_cfg.http_timeout_seconds = 1; if (g_cfg.http_timeout_seconds > 60) g_cfg.http_timeout_seconds = 60;
    if (g_cfg.bad_password_retry_seconds < 30) g_cfg.bad_password_retry_seconds = 30;
    for (int i = 0; i < g_cfg.backoff_count; i++) if (g_cfg.backoff[i] < 1) g_cfg.backoff[i] = 1;
    if (!g_cfg.ssid[0]) c_strcpy_s(g_cfg.ssid, sizeof(g_cfg.ssid), "YBU");
    if (!g_cfg.portal_host[0]) c_strcpy_s(g_cfg.portal_host, sizeof(g_cfg.portal_host), "10.10.252.1");
    return 1;
}

/* ---------------------------------------------------------------------- */
/* Paths, logging, state.                                                 */
/* ---------------------------------------------------------------------- */
static void join_path(WCHAR *out, u32 cap, const WCHAR *dir, const WCHAR *leaf) {
    u32 n = w_strlen(dir), i = 0; for (; i < n && i + 1 < cap; i++) out[i] = dir[i];
    if (i && out[i - 1] != L'\\' && i + 1 < cap) out[i++] = L'\\';
    u32 m = w_strlen(leaf); for (u32 k = 0; k < m && i + 1 < cap; k++) out[i++] = leaf[k]; out[i] = 0;
}
static void make_paths(void) {
    join_path(g_cfg_path, MAX_PATH_W, g_dir, L"ybu_config.json");
    join_path(g_state_path, MAX_PATH_W, g_dir, L"run_state.json");
    join_path(g_log_dir, MAX_PATH_W, g_dir, L"logs");
    join_path(g_log_path, MAX_PATH_W, g_log_dir, L"ybu_autologin.log");
    WCHAR tmp[32]; Buf b;
    buf_init(&b, g_filebuf, 64);
    b_printf(&b, "run_state.json.%u.tmp", (unsigned)GetCurrentProcessId());
    int n = (int)b.len; for (int i = 0; i < n; i++) tmp[i] = (WCHAR)(unsigned char)g_filebuf[i]; tmp[n] = 0;
    join_path(g_state_tmp, MAX_PATH_W, g_dir, tmp);
}

static void rotate_logs(void) {
    WIN32_FILE_ATTRIBUTE_DATA fa; if (!GetFileAttributesExW(g_log_path, GetFileExInfoStandard, &fa)) return;
    u64 sz = ((u64)fa.nFileSizeHigh << 32) | fa.nFileSizeLow; if (sz < LOG_LIMIT) return;
    WCHAR src[1100], dst[1100];
    for (int i = 2; i >= 1; i--) {
        u32 n = w_strlen(g_log_path); for (u32 k = 0; k <= n; k++) src[k] = g_log_path[k]; src[n] = L'.'; src[n + 1] = (WCHAR)('0' + i); src[n + 2] = 0;
        for (u32 k = 0; k <= n + 2; k++) dst[k] = src[k]; dst[n + 1] = (WCHAR)('0' + i + 1); MoveFileExW(src, dst, MOVEFILE_REPLACE_EXISTING);
    }
    u32 n = w_strlen(g_log_path); for (u32 k = 0; k <= n; k++) src[k] = g_log_path[k]; src[n] = L'.'; src[n + 1] = L'1'; src[n + 2] = 0;
    MoveFileExW(g_log_path, src, MOVEFILE_REPLACE_EXISTING);
}
static void log_line(const char *level, const char *msg) {
    rotate_logs(); CreateDirectoryW(g_log_dir, 0);
    /* Append-only access; adding GENERIC_WRITE would make each write restart at offset zero. */
    HANDLE h = CreateFileW(g_log_path, FILE_APPEND_DATA | SYNCHRONIZE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, 0, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (h == INVALID_HANDLE_VALUE) return;
    char line[2304]; Buf b; buf_init(&b, line, sizeof(line) - 2);
    char ts[20]; now_local(ts);
    b_printf(&b, "%s [%s] %s\n", ts, level, msg);
    if (!b.overflow && b.len >= 2 && b.p[b.len - 1] == '\n') b.p[b.len - 1] = '\r'; /* CRLF, sized below */
    /* buf had one extra reserved byte for this replacement */
    DWORD written = 0;
    if (b.len + 1 < sizeof(line)) { b.p[b.len++] = '\n'; b.p[b.len] = 0; }
    WriteFile(h, b.p, b.len, &written, 0); CloseHandle(h);
}

typedef struct {
    char started_at[20], target_ssid[65], ssid[65], portal[20], status[20], last_action[24], last_error[900], uid[128], ip[64], next_retry_at[24], last_login_at[24], updated_at_text[24];
    int connected, fail_streak;
} State;
static State g_st;

static void beat(void) {
    u64 ms = epoch_ms(); u64 sec = ms / 1000ULL; unsigned msec = (unsigned)(ms % 1000ULL);
    g_st.connected = g_st.connected ? 1 : 0;
    now_local(g_st.updated_at_text);
    char json[4096]; Buf b; buf_init(&b, json, sizeof(json));
    b_printf(&b, "{\n  \"pid\": %u,\n  \"started_at\": ", (unsigned)GetCurrentProcessId()); json_quote(&b, g_st.started_at);
    b_s(&b, ",\n  \"target_ssid\": "); json_quote(&b, g_st.target_ssid);
    b_printf(&b, ",\n  \"ssid\": "); json_quote(&b, g_st.ssid);
    b_printf(&b, ",\n  \"connected\": %s,\n  \"portal\": ", g_st.connected ? "true" : "false"); json_quote(&b, g_st.portal);
    b_s(&b, ",\n  \"status\": "); json_quote(&b, g_st.status);
    b_s(&b, ",\n  \"last_action\": "); json_quote(&b, g_st.last_action);
    b_s(&b, ",\n  \"last_error\": "); json_quote(&b, g_st.last_error);
    b_s(&b, ",\n  \"uid\": "); json_quote(&b, g_st.uid);
    b_s(&b, ",\n  \"ip\": "); json_quote(&b, g_st.ip);
    b_printf(&b, ",\n  \"fail_streak\": %d,\n  \"next_retry_at\": ", g_st.fail_streak); json_quote(&b, g_st.next_retry_at);
    b_s(&b, ",\n  \"last_login_at\": "); json_quote(&b, g_st.last_login_at);
    b_printf(&b, ",\n  \"updated_at\": %llu.%03u,\n  \"updated_at_text\": ", sec, msec); json_quote(&b, g_st.updated_at_text);
    b_s(&b, "\n}\n");
    if (b.overflow) return;
    HANDLE h = CreateFileW(g_state_tmp, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD w = 0; WriteFile(h, json, b.len, &w, 0); CloseHandle(h);
    MoveFileExW(g_state_tmp, g_state_path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
}

/* ---------------------------------------------------------------------- */
/* Credentials: existing DPAPI blob from the Python desktop app.          */
/* ---------------------------------------------------------------------- */
static int b64val(unsigned char c) { if (c >= 'A' && c <= 'Z') return c - 'A'; if (c >= 'a' && c <= 'z') return c - 'a' + 26; if (c >= '0' && c <= '9') return c - '0' + 52; if (c == '+') return 62; if (c == '/') return 63; return -1; }
static int base64_decode(const char *s, unsigned char *out, u32 cap, u32 *outlen) {
    u32 n = 0, len = c_strlen(s); if (len % 4) return 0;
    for (u32 i = 0; i < len; i += 4) {
        int a = b64val((unsigned char)s[i]), b = b64val((unsigned char)s[i + 1]); if (a < 0 || b < 0) return 0;
        int padc = s[i + 2] == '=', padd = s[i + 3] == '=';
        int c = padc ? 0 : b64val((unsigned char)s[i + 2]); int d = padd ? 0 : b64val((unsigned char)s[i + 3]);
        if ((padc && !padd) || c < 0 || d < 0) return 0;
        if ((padc || padd) && i + 4 != len) return 0;
        unsigned v = ((unsigned)a << 18) | ((unsigned)b << 12) | ((unsigned)c << 6) | (unsigned)d;
        if (n >= cap) return 0; out[n++] = (unsigned char)(v >> 16);
        if (!padc) { if (n >= cap) return 0; out[n++] = (unsigned char)(v >> 8); }
        if (!padd) { if (n >= cap) return 0; out[n++] = (unsigned char)v; }
    }
    *outlen = n; return 1;
}
static unsigned char g_enc[2308];
static int decrypt_credentials(void) {
    if (c_strncmp(g_cfg.dpapi_token, "dpapi:", 6) != 0) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置里的密码不是 DPAPI 密文，请重新保存账号密码"); return 0; }
    u32 enclen = 0;
    if (!base64_decode(g_cfg.dpapi_token + 6, g_enc, sizeof(g_enc), &enclen) || !enclen) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "DPAPI 密文格式不对，请重新保存账号密码"); return 0; }
    static const char entropy[] = "YBU-AutoLogin-v1";
    DATA_BLOB din = { enclen, g_enc }, dent = { (DWORD)(sizeof(entropy) - 1), (BYTE *)entropy }, dout = { 0, 0 };
    if (!CryptUnprotectData(&din, 0, &dent, 0, 0, 0, &dout)) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "密码解密失败：请在这个 Windows 用户下重新保存账号密码"); return 0; }
    if (!dout.cbData || dout.cbData >= sizeof(g_password)) { if (dout.pbData) LocalFree(dout.pbData); c_strcpy_s(g_parse_error, sizeof(g_parse_error), "密码长度异常，请重新保存账号密码"); return 0; }
    memcpy(g_password, dout.pbData, dout.cbData); g_password[dout.cbData] = 0; g_password_len = (int)(c_strlen(g_password));
    if (g_password_len != (int)dout.cbData) { memset(g_password, 0, sizeof(g_password)); g_password_len = 0; LocalFree(dout.pbData); c_strcpy_s(g_parse_error, sizeof(g_parse_error), "密码内容异常，请重新保存账号密码"); return 0; }
    secure_zero(dout.pbData, dout.cbData); LocalFree(dout.pbData);
    memset(g_enc, 0, enclen); memset(g_cfg.dpapi_token, 0, sizeof(g_cfg.dpapi_token));
    return g_password_len > 0;
}
static int load_config(void) {
    HANDLE h = CreateFileW(g_cfg_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (h == INVALID_HANDLE_VALUE) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "找不到配置文件，请先在「账号与设置」保存校园网账密"); return 0; }
    DWORD n = 0; BOOL ok = ReadFile(h, g_filebuf, sizeof(g_filebuf) - 1, &n, 0); CloseHandle(h);
    if (!ok || n >= sizeof(g_filebuf) - 1) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置文件读取失败或过大"); return 0; }
    g_filebuf[n] = 0; config_defaults(); int parsed = parse_config_text(g_filebuf, n);
    secure_zero(g_filebuf, sizeof(g_filebuf));
    if (!parsed) return 0;
    if (!g_cfg.username[0]) { c_strcpy_s(g_parse_error, sizeof(g_parse_error), "配置里没有上网账号，请先保存账号密码"); return 0; }
    return decrypt_credentials();
}

/* ---------------------------------------------------------------------- */
/* Wi-Fi state via native WLAN API (no netsh child process).              */
/* ---------------------------------------------------------------------- */
static int get_wifi(char ssid[65], char mac[13]) {
    ssid[0] = 0; mac[0] = 0; g_has_wlan_guid = 0;
    HANDLE h = 0; DWORD ver = 0;
    if (WlanOpenHandle(2, 0, &ver, &h) != ERROR_SUCCESS) return 0;
    PWLAN_INTERFACE_INFO_LIST list = 0;
    DWORD rc = WlanEnumInterfaces(h, 0, &list);
    if (rc == ERROR_SUCCESS && list) {
        for (DWORD i = 0; i < list->dwNumberOfItems; i++) {
            WLAN_INTERFACE_INFO *info = &list->InterfaceInfo[i];
            PWLAN_CONNECTION_ATTRIBUTES attr = 0; DWORD sz = 0;
            if (WlanQueryInterface(h, &info->InterfaceGuid, wlan_intf_opcode_current_connection, 0, &sz, (PVOID *)&attr, 0) == ERROR_SUCCESS && attr) {
                if (attr->isState == wlan_interface_state_connected) {
                    DOT11_SSID *d = &attr->wlanAssociationAttributes.dot11Ssid;
                    u32 n = d->uSSIDLength; if (n > 64) n = 64; memcpy(ssid, d->ucSSID, n); ssid[n] = 0;
                    const unsigned char *b = attr->wlanAssociationAttributes.dot11Bssid;
                    /* Note: BSSID is the access point, never used as the client's MAC. */
                    (void)b; (void)mac;
                    g_wlan_guid = info->InterfaceGuid; g_has_wlan_guid = 1;
                    WlanFreeMemory(attr); break;
                }
                WlanFreeMemory(attr);
            }
        }
        WlanFreeMemory(list);
    }
    WlanCloseHandle(h, 0);
    return ssid[0] != 0;
}

static void guid_text(const GUID *g, char out[40]) {
    Buf b; buf_init(&b, out, 40);
    b_printf(&b, "{%08X-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X}", g->Data1, g->Data2, g->Data3,
             g->Data4[0], g->Data4[1], g->Data4[2], g->Data4[3], g->Data4[4], g->Data4[5], g->Data4[6], g->Data4[7]);
}
static int ascii_ieq(const char *a, const char *b) {
    while (*a && *b) { char x = *a++, y = *b++; if (x >= 'A' && x <= 'Z') x += 32; if (y >= 'A' && y <= 'Z') y += 32; if (x != y) return 0; } return *a == 0 && *b == 0;
}
static int get_wifi_mac(char mac[13]) {
    mac[0] = 0; if (!g_has_wlan_guid) return 0;
    ULONG sz = 32768; IP_ADAPTER_ADDRESSES *buf = (IP_ADAPTER_ADDRESSES *)HeapAlloc(GetProcessHeap(), 0, sz); if (!buf) return 0;
    ULONG rc = GetAdaptersAddresses(AF_INET, GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER, 0, buf, &sz);
    int ok = 0;
    if (rc == NO_ERROR || rc == ERROR_BUFFER_OVERFLOW) {
        char gs[40]; guid_text(&g_wlan_guid, gs);
        for (IP_ADAPTER_ADDRESSES *a = buf; a && rc == NO_ERROR; a = a->Next) {
            if (a->AdapterName && ascii_ieq(a->AdapterName, gs) && a->PhysicalAddressLength >= 6) {
                Buf b; buf_init(&b, mac, 13); for (int i = 0; i < 6; i++) b_hex2(&b, a->PhysicalAddress[i], 0); ok = !b.overflow && b.len == 12; break;
            }
        }
    }
    HeapFree(GetProcessHeap(), 0, buf); return ok;
}

/* ---------------------------------------------------------------------- */
/* URL encoding, raw HTTP over Winsock, portal protocol.                  */
/* ---------------------------------------------------------------------- */
static int url_encode(char *dst, u32 cap, const unsigned char *src, int n) {
    Buf b; buf_init(&b, dst, cap); const char *hex = "0123456789ABCDEF";
    for (int i = 0; i < n; i++) {
        unsigned char c = src[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.' || c == '~') b_ch(&b, (char)c);
        else if (c == ' ') b_ch(&b, '+');
        else { b_ch(&b, '%'); b_ch(&b, hex[c >> 4]); b_ch(&b, hex[c & 15]); }
    }
    return !b.overflow;
}
static int wsa_init(void) {
    if (g_wsa_ready) return 1; WSADATA w; if (WSAStartup(MAKEWORD(2, 2), &w) != 0) return 0; g_wsa_ready = 1; return 1;
}
static int resolve_ipv4(const char *host, u16 port, struct sockaddr_in *sa) {
    memset(sa, 0, sizeof(*sa)); sa->sin_family = AF_INET; sa->sin_port = htons(port);
    unsigned long a = inet_addr(host); if (a != INADDR_NONE) { sa->sin_addr.s_addr = a; return 1; }
    struct addrinfo hints; memset(&hints, 0, sizeof(hints)); hints.ai_family = AF_INET; hints.ai_socktype = SOCK_STREAM; hints.ai_protocol = IPPROTO_TCP;
    struct addrinfo *res = 0; if (getaddrinfo(host, 0, &hints, &res) != 0 || !res) return 0;
    memcpy(sa, res->ai_addr, sizeof(struct sockaddr_in)); sa->sin_port = htons(port); freeaddrinfo(res); return 1;
}
static void set_error(const char *s) { c_strcpy_s(g_err, sizeof(g_err), s); }
static int local_ipv4(char out[64]) {
    out[0] = 0; if (!wsa_init()) { set_error("Winsock 初始化失败"); return 0; }
    struct sockaddr_in target; if (!resolve_ipv4(g_cfg.portal_host, 80, &target)) { set_error("无法解析门户地址"); return 0; }
    SOCKET s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP); if (s == INVALID_SOCKET) { set_error("无法创建本地地址探测套接字"); return 0; }
    DWORD timeout = 1000; setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&timeout, sizeof(timeout));
    struct sockaddr_in local; int ll = sizeof(local);
    if (connect(s, (const struct sockaddr *)&target, sizeof(target)) == 0 && getsockname(s, (struct sockaddr *)&local, &ll) == 0) {
        unsigned char *p = (unsigned char *)&local.sin_addr.s_addr; Buf b; buf_init(&b, out, 64); b_printf(&b, "%u.%u.%u.%u", p[0], p[1], p[2], p[3]);
    }
    closesocket(s); return out[0] != 0;
}
/* Stop reading a keep-alive response as soon as its declared body is complete. */
static int http_response_complete(const char *buf, u32 total) {
    u32 hend = 0;
    for (u32 i = 0; i + 3 < total; i++) {
        if (buf[i] == '\r' && buf[i + 1] == '\n' && buf[i + 2] == '\r' && buf[i + 3] == '\n') { hend = i + 4; break; }
    }
    if (!hend) return 0;
    for (u32 i = 0; i + 15 < hend; ) {
        u32 start = i;
        while (i < hend && buf[i] != '\n') i++;
        u32 line_end = i; i++;
        u32 p = start; while (p < line_end && buf[p] != ':') p++;
        if (p < line_end) {
            u32 k = p - start;
            if (k == 14 && starts_with_ci(buf + start, "content-length:")) {
                u32 clen = 0, digits = 0; p++;
                while (p < line_end && (buf[p] == ' ' || buf[p] == '\t')) p++;
                while (p < line_end && buf[p] >= '0' && buf[p] <= '9') { digits++; if (clen > 16777215u) return 0; clen = clen * 10 + (u32)(buf[p++] - '0'); }
                return digits && total - hend >= clen;
            }
        }
    }
    return 0;
}
/* Build into g_sendbuf, send, raw HTTP response in g_recvbuf. */
static int tcp_get(const char *host, int port, const char *path, char *out, int cap, int *outlen) {
    *outlen = 0; g_recvbuf[0] = 0;
    if (!wsa_init()) { set_error("Winsock 初始化失败"); return 0; }
    struct sockaddr_in sa; if (!resolve_ipv4(host, (u16)port, &sa)) { set_error("无法解析门户地址"); return 0; }
    Buf b; buf_init(&b, g_sendbuf, sizeof(g_sendbuf));
    b_printf(&b, "GET %s HTTP/1.1\r\nHost: %s", path, host);
    if (port != 80) b_printf(&b, ":%d", port);
    b_printf(&b, "\r\nUser-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36\r\nAccept: */*\r\nAccept-Language: zh-CN,zh;q=0.9\r\nAccept-Encoding: identity\r\nReferer: http://%s/\r\nConnection: close\r\n\r\n", host);
    if (b.overflow) { set_error("请求地址过长"); return 0; }
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP); if (s == INVALID_SOCKET) { set_error("创建网络套接字失败"); return 0; }
    u_long nb = 1; ioctlsocket(s, FIONBIO, &nb);
    int rc = connect(s, (const struct sockaddr *)&sa, sizeof(sa));
    if (rc == SOCKET_ERROR && WSAGetLastError() != WSAEWOULDBLOCK) { closesocket(s); set_error("连接门户失败"); return 0; }
    if (rc == SOCKET_ERROR) {
        fd_set wf, ef; FD_ZERO(&wf); FD_ZERO(&ef); FD_SET(s, &wf); FD_SET(s, &ef);
        struct timeval tv = { g_cfg.http_timeout_seconds, 0 };
        rc = select(0, 0, &wf, &ef, &tv);
        if (rc <= 0) { closesocket(s); set_error(rc == 0 ? "连接门户超时" : "连接门户失败"); return 0; }
        int soe = 0; int sl = sizeof(soe); getsockopt(s, SOL_SOCKET, SO_ERROR, (char *)&soe, &sl);
        if (soe != 0) { closesocket(s); Buf e; buf_init(&e, g_err, sizeof(g_err)); b_printf(&e, "连接门户失败（Winsock %d）", soe); return 0; }
    }
    nb = 0; ioctlsocket(s, FIONBIO, &nb);
    DWORD to = (DWORD)g_cfg.http_timeout_seconds * 1000; setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&to, sizeof(to)); setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (const char *)&to, sizeof(to));
    u32 sent = 0;
    while (sent < b.len) { int n = send(s, g_sendbuf + sent, (int)(b.len - sent), 0); if (n <= 0) { int e = WSAGetLastError(); closesocket(s); Buf q; buf_init(&q, g_err, sizeof(g_err)); b_printf(&q, "发送门户请求失败（Winsock %d）", e); return 0; } sent += (u32)n; }
    u32 total = 0;
    for (;;) {
        if (total >= sizeof(g_recvbuf) - 1) break;
        int n = recv(s, g_recvbuf + total, (int)(sizeof(g_recvbuf) - 1 - total), 0);
        if (n > 0) { total += (u32)n; g_recvbuf[total] = 0; if (http_response_complete(g_recvbuf, total)) break; continue; }
        if (n == 0) break;
        int e = WSAGetLastError(); if (e == WSAETIMEDOUT && total > 0) break;
        closesocket(s); Buf q; buf_init(&q, g_err, sizeof(g_err)); b_printf(&q, "接收门户响应失败（Winsock %d）", e); return 0;
    }
    closesocket(s); g_recvbuf[total] = 0;
    /* Never log g_sendbuf: a login request contains credentials. */
    secure_zero(g_sendbuf, sizeof(g_sendbuf));
    if (total < 12) { set_error("门户响应为空或过短"); return 0; }
    if (c_strncmp(g_recvbuf, "HTTP/1.", 7) != 0) { set_error("门户响应格式异常"); return 0; }
    char *hdr_end = 0; for (u32 i = 0; i + 3 < total; i++) if (g_recvbuf[i] == '\r' && g_recvbuf[i + 1] == '\n' && g_recvbuf[i + 2] == '\r' && g_recvbuf[i + 3] == '\n') { hdr_end = g_recvbuf + i + 4; break; }
    if (!hdr_end) { set_error("门户响应头不完整"); return 0; }
    int code = 0; for (int i = 9; i < 12 && g_recvbuf[i] >= '0' && g_recvbuf[i] <= '9'; i++) code = code * 10 + (g_recvbuf[i] - '0');
    if (code != 200) { Buf q; buf_init(&q, g_err, sizeof(g_err)); b_printf(&q, "门户返回 HTTP %d", code); return 0; }
    /* Look for chunked transfer coding only in the headers. */
    int chunked = 0;
    for (char *h = g_recvbuf; h + 19 < hdr_end; h++) {
        const char *needle = "transfer-encoding:"; int k = 0; while (needle[k]) { char x = h[k]; if (x >= 'A' && x <= 'Z') x += 32; if (x != needle[k]) break; k++; }
        if (!needle[k]) { for (char *v = h + k; v + 7 < hdr_end; v++) { const char *ch = "chunked"; int c = 0; while (ch[c]) { char x = v[c]; if (x >= 'A' && x <= 'Z') x += 32; if (x != ch[c]) break; c++; } if (!ch[c]) { chunked = 1; break; } } }
    }
    u32 blen = total - (u32)(hdr_end - g_recvbuf);
    if (!chunked) {
        if ((int)blen > cap) { set_error("门户响应过长"); return 0; }
        memcpy(out, hdr_end, blen); out[blen] = 0; *outlen = (int)blen; return 1;
    }
    /* Decode chunked in place; CRLF framing is preserved outside the copied bytes. */
    char *p = hdr_end, *dst = out, *end = g_recvbuf + total;
    for (;;) {
        u64 sz = 0; int digits = 0;
        while (p < end) { int h = hexval(*p); if (h < 0) break; sz = sz * 16 + (u64)h; p++; digits++; if (sz > (u64)cap) { set_error("门户响应过长"); return 0; } }
        if (!digits || p + 1 >= end || *p != '\r' || p[1] != '\n') { set_error("门户分块响应格式异常"); return 0; }
        p += 2; if (sz == 0) break; if (p + sz + 2 > end || (int)(dst - out) + (int)sz > cap) { set_error("门户分块响应不完整"); return 0; }
        memcpy(dst, p, (size_t)sz); dst += sz; p += sz; if (p + 1 >= end || *p != '\r' || p[1] != '\n') { set_error("门户分块响应格式异常"); return 0; } p += 2;
    }
    *dst = 0; *outlen = (int)(dst - out); return 1;
}

typedef struct {
    char result[80], ret_code[32], msg[768], uid[128], v4ip[64], ss5[64], olmac[96], mac[96], stime[64];
} Reply;
static Reply g_reply;
static int parse_flat_object(char *s, Reply *r) {
    memset(r, 0, sizeof(*r)); const char *end = s + c_strlen(s); JP j = { s, end, 0 }; jskip(&j);
    if (j.p >= j.end || *j.p != '{') return 0; j.p++;
    for (;;) {
        char key[80], val[1024]; jskip(&j);
        if (j.p < j.end && *j.p == '}') { j.p++; break; }
        if (!jstring(&j, key, sizeof(key))) return 0; jskip(&j); if (j.p >= j.end || *j.p++ != ':') return 0; jskip(&j); if (j.p >= j.end) return 0;
        val[0] = 0;
        if (*j.p == '"') { if (!jstring(&j, val, sizeof(val))) return 0; }
        else if (*j.p == '{' || *j.p == '[') { if (!jskip_value(&j)) return 0; }
        else { const char *st = j.p; while (j.p < j.end && *j.p != ',' && *j.p != '}' && *j.p != ' ' && *j.p != '\r' && *j.p != '\n' && *j.p != '\t') j.p++; u32 n = (u32)(j.p - st); if (n >= sizeof(val)) n = sizeof(val) - 1; memcpy(val, st, n); val[n] = 0; }
        char *target = 0; u32 cap = 0;
        if (c_streq(key, "result")) { target = r->result; cap = sizeof(r->result); } else if (c_streq(key, "ret_code")) { target = r->ret_code; cap = sizeof(r->ret_code); }
        else if (c_streq(key, "msg")) { target = r->msg; cap = sizeof(r->msg); } else if (c_streq(key, "uid")) { target = r->uid; cap = sizeof(r->uid); }
        else if (c_streq(key, "v4ip")) { target = r->v4ip; cap = sizeof(r->v4ip); } else if (c_streq(key, "ss5")) { target = r->ss5; cap = sizeof(r->ss5); }
        else if (c_streq(key, "stime")) { target = r->stime; cap = sizeof(r->stime); } else if (c_streq(key, "olmac")) { target = r->olmac; cap = sizeof(r->olmac); } else if (c_streq(key, "mac")) { target = r->mac; cap = sizeof(r->mac); }
        if (target) c_strcpy_s(target, cap, val);
        jskip(&j); if (j.p >= j.end) break; if (*j.p == ',') { j.p++; continue; } if (*j.p == '}') { j.p++; break; } return 0;
    }
    return 1;
}
static int parse_portal_json(const char *raw, Reply *r) {
    const char *p = raw; if ((unsigned char)p[0] == 0xef && (unsigned char)p[1] == 0xbb && (unsigned char)p[2] == 0xbf) p += 3;
    while (*p == ' ' || *p == '\r' || *p == '\n' || *p == '\t') p++;
    char *work = g_body;
    /* JSONP wrapper: callback( <object-or-encoded-string> ); */
    const char *lp = 0; for (const char *q = p; *q && *q != '{' && *q != '"'; q++) { if (*q == '(') { lp = q; break; } }
    if (lp) {
        const char *q = lp + 1; while (*q == ' ' || *q == '\r' || *q == '\n' || *q == '\t') q++;
        const char *e = q; u32 n = c_strlen(q); while (n && (q[n - 1] == ' ' || q[n - 1] == '\r' || q[n - 1] == '\n' || q[n - 1] == '\t' || q[n - 1] == ';' || q[n - 1] == ')')) n--;
        if (n + 1 > sizeof(g_body)) return 0; memcpy(g_body, q, n); g_body[n] = 0; e = g_body + n; p = g_body;
        if (*p == '"') {
            JP j = { p, e, 0 }; if (!jstring(&j, g_unquote, sizeof(g_unquote))) return 0; char *u = g_unquote; while (*u == ' ' || *u == '\n' || *u == '\r' || *u == '\t') u++; u32 un = c_strlen(u); while (un && (u[un - 1] == ' ' || u[un - 1] == '\n' || u[un - 1] == '\r' || u[un - 1] == '\t')) un--; if (un + 1 > sizeof(g_body)) return 0; memcpy(g_body, u, un); g_body[un] = 0;
        }
        return parse_flat_object(g_body, r);
    }
    u32 n = c_strlen(p); if (n + 1 > sizeof(g_body)) return 0; memcpy(work, p, n + 1); return parse_flat_object(work, r);
}
static int is_online(const Reply *r) {
    return c_streq(r->result, "1") || c_streq(r->result, "ok") || c_streq(r->result, "OK") || c_streq(r->result, "true") || c_streq(r->result, "True") || c_streq(r->result, "TRUE");
}
static int portal_status(void) {
    Buf b; buf_init(&b, g_pathbuf, sizeof(g_pathbuf)); b_printf(&b, "/drcom/chkstatus?callback=dr%llu", epoch_ms());
    if (b.overflow) { set_error("请求地址过长"); return 0; }
    int n = 0; if (!tcp_get(g_cfg.portal_host, 80, g_pathbuf, g_body, sizeof(g_body) - 1, &n)) return 0;
    if (!parse_portal_json(g_body, &g_reply)) { set_error("门户状态响应解析失败"); return 0; }
    return 1;
}
static const char *ret_hint(const char *r) {
    int v = str_to_int(r, -1);
    switch (v) { case 0: return "登录成功"; case 1: return "账号或密码不对"; case 2: return "IP 已经在线"; case 3: return "系统忙"; case 4: return "未知错误"; case 5: return "REQ_CHALLENGE 失败"; case 6: return "超时"; case 7: return "认证失败"; case 8: return "认证超时"; case 9: return "下线失败"; case 10: return "下线超时"; case 11: return "其他错误"; default: return "未知返回码"; }
}
static void normalize_mac(const char *in, char out[13]) {
    u32 n = 0; if (in) for (; *in && n < 12; in++) { char c = *in; if (c >= '0' && c <= '9') out[n++] = c; else if (c >= 'a' && c <= 'f') out[n++] = c; else if (c >= 'A' && c <= 'F') out[n++] = (char)(c + 32); }
    out[n] = 0; while (n < 12) out[n++] = '0'; out[12] = 0;
}
static int valid_mac(const char *m) { if (c_strlen(m) != 12) return 0; for (int i = 0; i < 12; i++) if (!((m[i] >= '0' && m[i] <= '9') || (m[i] >= 'a' && m[i] <= 'f'))) return 0; return !c_streq(m, "000000000000"); }

typedef struct { int ok, stage; char ret_code[32], msg[768], result[80], uid[128]; } LoginResult;
static LoginResult g_login;

static void perform_login(const char *wifi_mac) {
    memset(&g_login, 0, sizeof(g_login)); g_login.stage = 1;
    char ip[64]; local_ipv4(ip);
    if (!ip[0] || c_strncmp(ip, "169.254.", 8) == 0 || c_strncmp(ip, "127.", 4) == 0 || c_streq(ip, "0.0.0.0")) {
        g_login.stage = 0;
        Buf b; buf_init(&b, g_login.msg, sizeof(g_login.msg)); b_printf(&b, "还没拿到有效 IPv4（%s），等网络就绪", ip[0] ? ip : "无"); return;
    }
    char mac[13]; mac[0] = 0; char m[13];
    normalize_mac(g_reply.olmac, m); if (valid_mac(m)) c_strcpy_s(mac, sizeof(mac), m);
    if (!mac[0]) { normalize_mac(g_reply.mac, m); if (valid_mac(m)) c_strcpy_s(mac, sizeof(mac), m); }
    if (!mac[0]) { normalize_mac(wifi_mac, m); if (valid_mac(m)) c_strcpy_s(mac, sizeof(mac), m); }
    if (!mac[0]) { if (get_wifi_mac(m)) c_strcpy_s(mac, sizeof(mac), m); }
    /* Even if the local MAC is unavailable, the portal accepts the login request; keep the field empty rather than using the AP BSSID. */
    if (!url_encode(g_url_user, sizeof(g_url_user), (const unsigned char *)g_cfg.username, (int)c_strlen(g_cfg.username)) || !url_encode(g_url_pass, sizeof(g_url_pass), (const unsigned char *)g_password, g_password_len)) {
        g_login.stage = 0; c_strcpy_s(g_login.msg, sizeof(g_login.msg), "账号或密码过长，无法编码"); return;
    }
    Buf b; buf_init(&b, g_secret_path, sizeof(g_secret_path));
    b_printf(&b, "/eportal/?c=Portal&a=login&callback=dr%llu&login_method=", epoch_ms());
    url_encode(g_pathbuf, sizeof(g_pathbuf), (const unsigned char *)g_cfg.login_method, (int)c_strlen(g_cfg.login_method)); b_s(&b, g_pathbuf);
    b_s(&b, "&user_account="); b_s(&b, g_url_user); b_s(&b, "&user_password="); b_s(&b, g_url_pass);
    b_s(&b, "&wlan_user_ip="); url_encode(g_pathbuf, sizeof(g_pathbuf), (const unsigned char *)ip, (int)c_strlen(ip)); b_s(&b, g_pathbuf);
    b_s(&b, "&wlan_user_ipv6=&wlan_user_mac="); b_s(&b, mac);
    b_s(&b, "&wlan_ac_ip=&wlan_ac_name=&jsVersion="); url_encode(g_pathbuf, sizeof(g_pathbuf), (const unsigned char *)g_cfg.js_version, (int)c_strlen(g_cfg.js_version)); b_s(&b, g_pathbuf);
    secure_zero(g_url_pass, sizeof(g_url_pass));
    if (b.overflow) { secure_zero(g_secret_path, sizeof(g_secret_path)); g_login.stage = 0; c_strcpy_s(g_login.msg, sizeof(g_login.msg), "登录请求过长"); return; }
    int n = 0; char resp_raw[2048];
    if (!tcp_get(g_cfg.portal_host, g_cfg.eportal_port, g_secret_path, resp_raw, sizeof(resp_raw) - 1, &n)) {
        c_strcpy_s(g_login.msg, sizeof(g_login.msg), g_err); secure_zero(g_secret_path, sizeof(g_secret_path)); g_login.stage = 0; return;
    }
    secure_zero(g_secret_path, sizeof(g_secret_path));
    /* Portal login replies are small; parse through g_body after copying. */
    Reply r; if (!parse_portal_json(resp_raw, &r)) { c_strcpy_s(g_login.msg, sizeof(g_login.msg), "登录响应解析失败"); g_login.stage = 0; return; }
    c_strcpy_s(g_login.ret_code, sizeof(g_login.ret_code), r.ret_code); c_strcpy_s(g_login.msg, sizeof(g_login.msg), r.msg); c_strcpy_s(g_login.result, sizeof(g_login.result), r.result);
    char logmsg[900]; Buf lm; buf_init(&lm, logmsg, sizeof(logmsg)); b_printf(&lm, "门户登录返回：ret_code=%s（%s），result=%s，ip=%s，mac=%s", r.ret_code[0] ? r.ret_code : "None", ret_hint(r.ret_code), r.result[0] ? r.result : "空", ip, mac[0] ? mac : "无");
    if (!lm.overflow) log_line("INFO", logmsg);
    if (str_to_int(r.ret_code, -1) == 1) { g_login.stage = 3; return; }
    for (int attempt = 0; attempt < 3; attempt++) {
        sleep_ms(attempt == 0 ? 800 : 1000);
        if (portal_status()) {
            if (is_online(&g_reply)) { g_login.ok = 1; g_login.stage = 4; c_strcpy_s(g_login.uid, sizeof(g_login.uid), g_reply.uid[0] ? g_reply.uid : g_cfg.username); return; }
        } else {
            char em[600]; Buf eb; buf_init(&eb, em, sizeof(em)); b_printf(&eb, "登录后复核状态查询异常：%s", g_err); if (!eb.overflow) log_line("INFO", em);
        }
    }
    g_login.stage = 3;
}
static void describe_failure(const LoginResult *lr, char *out, u32 cap) {
    Buf b; buf_init(&b, out, cap);
    if (lr->stage == 0) b_s(&b, lr->msg[0] ? lr->msg : "网络异常");
    else b_printf(&b, "门户返回 ret_code=%s（%s）、result=%s、msg=%s；状态复核仍未在线", lr->ret_code[0] ? lr->ret_code : "None", ret_hint(lr->ret_code), lr->result[0] ? lr->result : "空", lr->msg[0] ? lr->msg : "空");
}

/* ---------------------------------------------------------------------- */
/* Watch loop.                                                            */
/* ---------------------------------------------------------------------- */
static void trim_memory(void) {
    HeapCompact(GetProcessHeap(), 0);
    SetProcessWorkingSetSize(GetCurrentProcess(), (SIZE_T)-1, (SIZE_T)-1);
}
static void set_common(const char *status, const char *portal, const char *action, const char *error) {
    c_strcpy_s(g_st.status, sizeof(g_st.status), status); c_strcpy_s(g_st.portal, sizeof(g_st.portal), portal);
    c_strcpy_s(g_st.last_action, sizeof(g_st.last_action), action); c_strcpy_s(g_st.last_error, sizeof(g_st.last_error), error);
}
static void watch_loop(void) {
    memset(&g_st, 0, sizeof(g_st)); now_local(g_st.started_at); c_strcpy_s(g_st.target_ssid, sizeof(g_st.target_ssid), g_cfg.ssid);
    set_common("starting", "unknown", "starting", ""); beat();
    char startmsg[512]; Buf sb; buf_init(&sb, startmsg, sizeof(startmsg));
    b_printf(&sb, "自动登录守护启动（原生轻量版 v%s）：目标 SSID=%s，账号=%s，轮询=%d秒", APP_VERSION, g_cfg.ssid, g_cfg.username, g_cfg.poll_seconds);
    if (!sb.overflow) log_line("INFO", startmsg);
    int on_target = 0, online = -1, fail_streak = 0; u64 next_try = 0; char last_outside[65]; c_strcpy_s(last_outside, sizeof(last_outside), "<init>");
    for (;;) {
        char ssid[65], wifi_mac[13]; get_wifi(ssid, wifi_mac);
        if (!c_streq(ssid, g_cfg.ssid)) {
            if (on_target || !c_streq(last_outside, ssid)) {
                char msg[512]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "当前未连接 %s（当前 SSID：%s），待机中，连上后自动检测", g_cfg.ssid, ssid[0] ? ssid : "未连接"); if (!b.overflow) log_line("INFO", msg);
            }
            c_strcpy_s(last_outside, sizeof(last_outside), ssid); on_target = 0; online = -1; fail_streak = 0; next_try = 0;
            g_st.connected = 0; c_strcpy_s(g_st.ssid, sizeof(g_st.ssid), ssid); c_strcpy_s(g_st.uid, sizeof(g_st.uid), ""); c_strcpy_s(g_st.ip, sizeof(g_st.ip), ""); c_strcpy_s(g_st.next_retry_at, sizeof(g_st.next_retry_at), "");
            g_st.fail_streak = 0; set_common("standby", "unknown", "idle", ""); beat(); trim_memory(); sleep_ms((u32)g_cfg.poll_seconds * 1000u); continue;
        }
        c_strcpy_s(last_outside, sizeof(last_outside), "");
        if (!on_target) {
            char msg[320]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "已连接 %s，开始检查登录状态", g_cfg.ssid); if (!b.overflow) log_line("INFO", msg);
            on_target = 1; online = -1; fail_streak = 0; next_try = 0; g_st.connected = 1; c_strcpy_s(g_st.ssid, sizeof(g_st.ssid), ssid); c_strcpy_s(g_st.uid, sizeof(g_st.uid), ""); c_strcpy_s(g_st.next_retry_at, sizeof(g_st.next_retry_at), "");
            g_st.fail_streak = 0; set_common("checking", "checking", "checking", ""); beat();
        }
        if (!portal_status()) {
            char msg[600]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "门户状态查询异常：%s；稍后重试", g_err); if (!b.overflow) log_line("WARNING", msg);
            g_st.connected = 1; c_strcpy_s(g_st.ssid, sizeof(g_st.ssid), ssid); set_common("checking", "error", "retrying", g_err); beat(); trim_memory(); sleep_ms((u32)(g_cfg.poll_seconds < 3 ? g_cfg.poll_seconds : 3) * 1000u); continue;
        }
        if (is_online(&g_reply)) {
            if (online != 1) {
                char msg[600]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "登录状态：在线（uid=%s，v4ip=%s），无需登录", g_reply.uid[0] ? g_reply.uid : "?", (g_reply.v4ip[0] ? g_reply.v4ip : (g_reply.ss5[0] ? g_reply.ss5 : "?"))); if (!b.overflow) log_line("INFO", msg);
            }
            online = 1; fail_streak = 0; next_try = 0; g_st.connected = 1; c_strcpy_s(g_st.ssid, sizeof(g_st.ssid), ssid); c_strcpy_s(g_st.uid, sizeof(g_st.uid), g_reply.uid);
            c_strcpy_s(g_st.ip, sizeof(g_st.ip), g_reply.v4ip[0] ? g_reply.v4ip : g_reply.ss5); c_strcpy_s(g_st.next_retry_at, sizeof(g_st.next_retry_at), ""); g_st.fail_streak = 0; set_common("online", "online", "none", ""); beat(); trim_memory(); sleep_ms((u32)g_cfg.poll_seconds * 1000u); continue;
        }
        if (online != 0) {
            char msg[300]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "登录状态：未登录（chkstatus result=%s）", g_reply.result[0] ? g_reply.result : "空"); if (!b.overflow) log_line("INFO", msg);
        }
        online = 0; g_st.connected = 1; c_strcpy_s(g_st.ssid, sizeof(g_st.ssid), ssid); c_strcpy_s(g_st.uid, sizeof(g_st.uid), "");
        char ip[64]; c_strcpy_s(ip, sizeof(ip), g_reply.v4ip[0] ? g_reply.v4ip : g_reply.ss5); if (!ip[0]) local_ipv4(ip);
        if (monotonic_ms() < next_try) {
            c_strcpy_s(g_st.ip, sizeof(g_st.ip), ip); g_st.fail_streak = fail_streak; set_common("offline", "offline", "waiting", g_st.last_error); beat(); trim_memory(); sleep_ms((u32)g_cfg.poll_seconds * 1000u); continue;
        }
        {
            char msg[400]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "尝试自动登录 %s ...", g_cfg.username); if (!b.overflow) log_line("INFO", msg);
        }
        c_strcpy_s(g_st.ip, sizeof(g_st.ip), ip); c_strcpy_s(g_st.next_retry_at, sizeof(g_st.next_retry_at), ""); g_st.fail_streak = fail_streak; set_common("offline", "offline", "logging_in", ""); beat();
        perform_login(wifi_mac);
        if (g_login.ok) {
            char uid[128]; c_strcpy_s(uid, sizeof(uid), g_login.uid[0] ? g_login.uid : g_cfg.username);
            char msg[400]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "自动登录成功，复核状态：在线（uid=%s）", uid); if (!b.overflow) log_line("INFO", msg);
            online = 1; fail_streak = 0; next_try = 0; local_ipv4(ip); c_strcpy_s(g_st.uid, sizeof(g_st.uid), uid); c_strcpy_s(g_st.ip, sizeof(g_st.ip), ip); c_strcpy_s(g_st.next_retry_at, sizeof(g_st.next_retry_at), ""); g_st.fail_streak = 0; now_local(g_st.last_login_at); set_common("online", "online", "login_success", ""); beat();
        } else {
            fail_streak++; describe_failure(&g_login, g_desc, sizeof(g_desc));
            int delay = g_cfg.bad_password_retry_seconds; if (str_to_int(g_login.ret_code, -1) != 1) { int idx = fail_streak - 1; if (idx >= g_cfg.backoff_count) idx = g_cfg.backoff_count - 1; if (idx < 0) idx = 0; delay = g_cfg.backoff[idx]; }
            next_try = monotonic_ms() + (u64)delay * 1000ULL;
            char msg[1400]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "自动登录未成功（连续第 %d 次）：%s；%d 秒后再试", fail_streak, g_desc, delay); if (!b.overflow) log_line("WARNING", msg);
            fmt_epoch_local(epoch_sec() + (u64)delay, g_st.next_retry_at); g_st.fail_streak = fail_streak; set_common("offline", "offline", "login_failed", g_desc); beat();
        }
        trim_memory(); sleep_ms((u32)g_cfg.poll_seconds * 1000u);
    }
}

/* ---------------------------------------------------------------------- */
/* Entry point.                                                           */
/* ---------------------------------------------------------------------- */
static void parse_data_dir(void) {
    GetModuleFileNameW(0, g_dir, MAX_PATH_W); u32 n = w_strlen(g_dir), cut = 0;
    for (u32 i = 0; i < n; i++) if (g_dir[i] == L'\\' || g_dir[i] == L'/') cut = i; if (cut) g_dir[cut] = 0;
    const WCHAR *cmd = GetCommandLineW(); if (!cmd) return;
    for (const WCHAR *p = cmd; *p; p++) {
        if (*p == L'-' && p[1] == L'-' && p[2] == L'd' && p[3] == L'a' && p[4] == L't' && p[5] == L'a' && p[6] == L'-' && p[7] == L'd' && p[8] == L'i' && p[9] == L'r' && (p[10] == 0 || p[10] == L' ' || p[10] == L'\t' || p[10] == L'"')) {
            p += 10; while (*p == L' ' || *p == L'\t') p++;
            /* A quoted path may contain spaces; an unquoted path ends at whitespace. */
            int quoted = (*p == L'"'); if (quoted) p++;
            u32 k = 0;
            while (*p && (quoted ? *p != L'"' : (*p != L' ' && *p != L'\t')) && k + 1 < MAX_PATH_W) g_dir[k++] = *p++;
            if (k) { g_dir[k] = 0; while (k > 1 && (g_dir[k - 1] == L'\\' || g_dir[k - 1] == L'/')) g_dir[--k] = 0; return; }
        }
    }
}
static int has_switch(const WCHAR *name) {
    const WCHAR *cmd = GetCommandLineW(); u32 n = w_strlen(name); if (!cmd) return 0;
    for (const WCHAR *p = cmd; *p; p++) { u32 i = 0; while (i < n && p[i] == name[i]) i++; if (i == n && (p[i] == 0 || p[i] == L' ' || p[i] == L'\t' || p[i] == L'"')) return 1; } return 0;
}
static void write_stdout(const char *s) { HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE); if (h == INVALID_HANDLE_VALUE || !h) return; DWORD w = 0; WriteFile(h, s, c_strlen(s), &w, 0); }

static DWORD WINAPI init_thread(void *unused) {
    (void)unused; make_paths();
    if (has_switch(L"--version")) { write_stdout("YBU AutoLogin 原生轻量守护 " APP_VERSION "\r\n"); return 0; }
    CreateDirectoryW(g_log_dir, 0);
    SetLastError(0);
    g_mutex = CreateMutexW(0, 0, TASK_MUTEX); DWORD mutex_err = GetLastError(); if (!g_mutex) return 3;
    if (mutex_err == ERROR_ALREADY_EXISTS) { log_line("INFO", "已经有一个 YBU 自动登录守护在运行，本实例退出"); return 0; }
    if (!load_config()) {
        char msg[400]; Buf b; buf_init(&b, msg, sizeof(msg)); b_printf(&b, "原生守护无法启动：%s", g_parse_error); log_line("ERROR", msg);
        memset(&g_st, 0, sizeof(g_st)); now_local(g_st.started_at); c_strcpy_s(g_st.target_ssid, sizeof(g_st.target_ssid), g_cfg.ssid); set_common("error", "unknown", "error", g_parse_error); beat();
        return 2;
    }
    watch_loop(); return 0;
}
void mainCRTStartup(void) {
    parse_data_dir();
    HANDLE t = CreateThread(0, 0, init_thread, 0, 0, 0);
    if (t) { WaitForSingleObject(t, INFINITE); DWORD code = 0; GetExitCodeThread(t, &code); ExitProcess(code); }
    ExitProcess(1);
}
