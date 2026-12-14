# Handoff for Claude Code, 2026-12-14

[日本語](claude-code-handoff-2026-12-14.ja.md) · [README](../../README.md) · [Development plan](../development-plan.md) · [Handoff](../../HANDOFF.md)

Written on 2026-12-14 at the maintainer's request, at `71b5a55`, by a Claude Fable 5.2 session in a cloud workspace that built nothing and ran no checker. The session reviewed the kirimasim series for what practical SoC verification needs. This note lists what that review leaves here. It changes neither the development plan nor the supported scope. Where this note and the [handoff](../../HANDOFF.md) differ, the handoff holds.

## The four items of the review

| Item | Aim | Work in this repository |
|---|---|---|
| A1 | Formal checks of multi-bit blocks, and unbounded proofs, inside what the series has confirmed | Below |
| A2 | Equivalence checks as items of the verification plan, in the same report as simulation | None. Section 9 of the plan leaves equivalence checking out, and the review recommends keeping it so |
| A3 | Assertions on several clocks in kirimasim | None. Section 9 of the plan leaves several clocks out |
| A4 | Coverage measured by kirimasim in the report, with expressions and FSMs counted | None |

Each repository of the series that has work carries a note of this date: `docs/notes/claude-code-handoff-2026-12-14` in kirimasim, kirimasim-regress, kirimasim-unr and kirimasim-formal-tests, and `kirima/handoff-2026-12-14.ja.md` in kirimasim-formal.

## What the review found for A1

- The scope that the series has confirmed is that of shared specification 0.2: one clock, one-bit inputs and registers, bounded model checking. Blocks of real designs are multi-bit, so no property of such a block has a result that both checkers confirm.
- The fork passes its input to the upstream tool without limiting widths, and the upstream documents describe multi-bit RTL and unbounded engines. The series has confirmed none of that. This checker rejects multi-bit input with exit code 2.
- Until P2 is done here, a multi-bit result of the fork has no independent checker. The note in kirimasim-formal-tests asks the maintainer how such results are shown meanwhile.
- D2 (the names of the budget arguments and report fields) and D4 (the form of multi-bit values in `trace`) are decided with the shared tests. The note there asks for a proposal of shared specification 0.3 that settles both.

## What to do

1. Keep the order of the development plan: P1.2, P1.3, P4a, then P2. P1.3 and P4a answer requests N1 and N2 of kirimasim-unr.
2. Ask the maintainer whether M0 of P2 (splitting the implementation without changing behaviour) starts in parallel with P1.2. The plan allows it, and it shortens the time until multi-bit input is accepted.
3. When the proposal of shared specification 0.3 is out, read it against D2 and D4 of the plan and report the differences to the maintainer. Change nothing here before 0.3 is approved.
4. Compare the acceptance criteria of M2 and M6 of P2 with the first two steps of acceptance that the shared tests propose (an adder and a counter of width 2, then the control of synchronous FIFOs of 1 and 3 entries). Report where they differ.
5. Leave what section 9 of the plan leaves out (several clocks, equivalence checking, liveness) as it is.

## Questions for the maintainer

1. The order of this checker.
   - (a) The order of the plan, with M0 of P2 started in parallel (recommended)
   - (b) P2 before P1.3 and P4a. Requests N1 and N2 of kirimasim-unr then wait, and path B of its U2b needs N2
2. Whether the unbounded verdict of the series may rest on P4a here as one of its independent checks. The proposal of shared specification 0.3 asks the same question from the other side.

## Rules

- A change that widens what is accepted comes with what section 5 of the plan lists: tests of acceptance, tests that reject the neighbouring unsupported constructs, and the wider generator and enumeration of the random differential test.
- Commits carry the trailer `Assisted-by: <tool>:<model>` and no `Co-Authored-By`. On 2026-12-14 the maintainer decided this for every repository of the series. Commits already pushed are not rewritten.
- A report says what ran and what it printed, what did not run, and what is not confirmed.
