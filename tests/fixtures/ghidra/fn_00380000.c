
// ######## FUN_140380010 rva 0x380010

void FUN_140380010(longlong param_1,longlong param_2,char *param_3)

{
  *(float *)(param_1 + 0x35c) = 1.0;
  return;
}


// ######## what rva 0x38dbe0

/* Library Function - Single Match
    public: virtual char const * __ptr64 __cdecl std::future_error::what(void)const __ptr64 */

char * __thiscall std::future_error::what(future_error *this)

{
  return "future_error";
}
