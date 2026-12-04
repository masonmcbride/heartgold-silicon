# PC storage button pickup state fix

LLDB reproduction used copies of the runtime save and firmware, Metal scale 1,
with environment inheritance disabled and no screenshot capture.

In Move Pokémon, open the party panel, select a party Pokémon with A, and
choose Move. `PCBox_State_SetupBoxTrayInput` called `PCBox_PickUpTrayMon`
but discarded its next-state result, cleared `moveWithButtons`, and reached
the end of a non-void function. On the native build this returned zero,
re-entering `PCBox_State_Init` without teardown. A hardware watchpoint on
`PCBoxWork.view` caught the second allocation with `selectedSlot=30` and
`nextState=115`. Continuing caught the old VBlank task in
`PCBox_UpdateDetailPanel` -> `BgCellManager_UpdateCellMove`, dereferencing
an uninitialized panel in the replacement view.

The source adaptation retains the pickup animation state, clears the input
flag after the pickup call (preserving its animation setup semantics), and
returns that state. Pinned upstream sources are unchanged. A source SHA
protects the adaptation against drift.

The regression compiles the actual adapted state handler with return-type
errors enabled and ASan/UBSan. It exercises 1,000 button pickups and both
normal/item tray setup branches, checking the returned state and flag reset.
The existing real-asset thumbnail ownership and native-pointer test remains.

This establishes the faulty state transition and its fix without images.
It does not establish pixel-perfect visual correctness of every PC screen.

Validation: canonical `./build.sh` passed all 144 tests (83.6 seconds).
The adapted handler regression and existing thumbnail test passed ASan/UBSan.
A fresh LLDB run replayed the party-button/A/A/A sequence that previously
returned zero: the view stayed at `0x1009151b0`, selected party slot 30,
party layout 2, with `moveWithButtons` cleared and the pickup state active.
A subsequent touch at box slot 0 and B returned to the party panel without
reallocation or exception. This is text/state validation, not visual approval.
Original save and firmware SHA-256 checks passed after testing.
