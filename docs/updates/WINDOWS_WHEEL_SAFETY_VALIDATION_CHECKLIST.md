# Windows GUI Wheel Safety — Manual Validation Checklist

Status: **USER_VALIDATION_REQUIRED**. No real Windows mouse or touchpad result
has been recorded in this document. The offscreen Qt runs do not establish that
an ignored child wheel event scrolls its parent page on Windows.

## Record before testing

- [ ] Record Windows edition/build, AutoGMX version shown by the GUI, Python and
  PySide6 versions, display scaling, and whether the test is packaged or source
  launch.
- [ ] Record the mouse model and driver for a traditional wheel mouse.
- [ ] Record the touchpad model/driver and Windows precision-touchpad status,
  when a precision touchpad is available.
- [ ] Capture screenshots or a short recording showing each checked page and
  retain a concise observed-versus-expected note.

## Procedure and expected result

For every applicable control below, first note its value/selection. Hover the
pointer directly over the control and perform rapid upward and downward wheel
input. The expected result is that the control value/selection remains
unchanged. On a page with an enclosing scroll area, also confirm that the page
continues to scroll; do not use a manually moved scrollbar as a substitute.

Repeat each applicable item with a traditional wheel mouse, including rapid
wheel use. When available, repeat with a precision touchpad using its normal
two-finger scroll gesture. Record `PASS`, `FAIL`, or `NOT APPLICABLE` beside
each item; leave the overall status `USER_VALIDATION_REQUIRED` until actual
Windows results are reviewed.

## Project page

- [ ] On the Project page, test representative combo, integer, and double
  controls in the parameter form. Values/selections stay unchanged while the
  parameter page scrolls.
- [ ] Set `temperature=300 K`. Perform **20 consecutive wheel steps** over the
  temperature control; it remains `300 K` and the enclosing page scrolls.
- [ ] Verify deliberate editing remains available: keyboard adjustment/direct
  typing for spin boxes, native increment/decrement buttons, and choosing an
  item from an opened combo popup.

## Analysis and selected-residue pages

- [ ] On the Analysis page, test representative combo, integer, and double
  controls. Their values/selections remain unchanged while the Analysis page
  scrolls.
- [ ] Set `max_analysis_frames=5000` with
  `analysis_execution_profile=平衡`. Perform rapid wheel input over the frame
  control; both the numeric value and selected profile remain unchanged while
  the page scrolls.
- [ ] Set the RMSD reference-mode combo to a known selection. Wheel over the
  closed combo while the page scrolls; the RMSD reference-mode selection is
  unchanged.
- [ ] On the Selected Residue page/panel, test its reference-mode combo,
  reference-frame integer control, and reference-time double control. Values
  stay unchanged and the enclosing Analysis page scrolls when applicable.

## HEME and Buffer panels

- [ ] In the HEME panel, test combo, integer, and double controls. Their values
  remain unchanged; confirm the enclosing Project parameter page scrolls.
- [ ] In each Buffer panel that is present (explicit buffer and phosphate
  buffer), test the available combo, integer, and double controls. Their values
  remain unchanged; confirm the enclosing Project parameter page scrolls.

## Dialog and wizard coverage

- [ ] In the Linux Export dialog, test scheduler/GPU combo controls and
  nodes/MPI/OpenMP/GPU-count integer controls. Wheel input does not change any
  value or selection. If the dialog has an independently scrollable region,
  confirm that region scrolls normally.
- [ ] In the Install Wizard mode page, test mode, GROMACS version, and GROMACS
  acceleration combos. Wheel input does not change the selected item. If the
  wizard page has a scrollable region, confirm it scrolls normally.

## Completion record

- [ ] Attach the environment record and evidence for every `PASS`/`FAIL`/`NOT
  APPLICABLE` item.
- [ ] Record any failing control, original and final value/selection, input
  device, exact gesture, page/dialog, and whether the enclosing page scrolled.
- [ ] Change this checklist status from `USER_VALIDATION_REQUIRED` only after
  actual Windows results have been supplied and reviewed.
