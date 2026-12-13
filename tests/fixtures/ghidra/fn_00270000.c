
// ######## FUN_140271120 rva 0x271120

undefined8 * FUN_140271120(undefined8 *param_1,longlong param_2)

{
  float fVar1;
  undefined8 *puVar4;
  undefined8 auStack_28 [4];

  *param_1 = GameType::vftable;
  param_1[1] = *(undefined8 *)(param_2 + 8);
  fVar1 = *(float *)(param_2 + 0x35c);
  *(float *)(param_2 + 0x35c) = fVar1 * _DAT_141c5a734;
  *(undefined *)((longlong)param_1 + 0x884) = 0;
  *(int *)(param_1 + 2) += 1;
  auStack_28[1] = 0;
  puVar4 = (undefined8 *)(**(code **)(*(longlong *)PTR_PTR_1420880c8 + 8))(PTR_PTR_1420880c8,0x28);
  FUN_140380010(puVar4,(longlong)(param_2 - 4),"muzzleImpulseFactor");
  FUN_140271290(param_1,s_initSpeed_1418a2b30,DAT_141a902d0);
  *(code **)(param_1 + 3) = FUN_14014c0a4;
  *param_1 = enf::CThread::ParamsMethod<class_BankHashesCalculatorThread>::vftable;
  return param_1;
}


// ######## FUN_140271290 rva 0x271290

void FUN_140271290(undefined8 *param_1,char *param_2,undefined8 param_3)

{
  if (*(int *)(param_1 + 0x10) == 0) {
    FUN_140271120(param_1,0);
  }
  thunk_FUN_140380010(param_1,"Error: can\'t resize AutoArray","\n");
  return;
}
