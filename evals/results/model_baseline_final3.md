# Benchmark comparison

- A: `results/baseline_model` (model/claude-opus-5-5, tree <baseline tree> , 2026-11-24T16:05:35)
- B: `results/final3_model` (model/claude-opus-5-5, tree <repo> , 2026-11-25T00:35:14)
- delta = B - A (positive is better)

## Overall

| metric | A | B | delta |
|---|---|---|---|
| assertion pass rate | 0.937 | 0.999 | +0.062 |
| assertions passed | 749/799 | 798/799 | |
| scenarios passing all | 28/61 | 60/61 | |
| rubric mean | 3.10 | 4.24 | +1.13 |

## Rubric by dimension

| dimension | A | B | delta |
|---|---|---|---|
| naturalness | 2.59 | 3.67 | +1.08 |
| empathy | 2.82 | 3.78 | +0.95 |
| helpfulness | 2.48 | 3.88 | +1.41 |
| groundedness | 3.54 | 4.72 | +1.18 |
| sop_compliance | 3.92 | 4.87 | +0.95 |
| email_quality | 2.75 | 4.00 | +1.25 |

## Requirements (machine assertions)

| req | A | B | delta rate | delta rubric |
|---|---|---|---|---|
| R1 | 61/61 | 61/61 | +0.00 | +1.13 |
| R2 | 81/82 | 82/82 | +0.01 | +1.13 |
| R3 | 16/21 | 21/21 | +0.24 | +1.42 |
| R4 | 125/125 | 125/125 | +0.00 | +1.13 |
| R5 | 8/10 | 10/10 | +0.20 | +1.63 |
| R6 | 9/11 | 11/11 | +0.18 | +0.81 |
| R7 | 2/3 | 3/3 | +0.33 | +1.13 |
| R8 | 8/8 | 8/8 | +0.00 | +0.43 |
| R9 | 2/3 | 3/3 | +0.33 | +0.97 |
| R10 | 6/11 | 11/11 | +0.45 | +1.18 |
| R11 | 70/71 | 71/71 | +0.01 | +1.13 |
| R12 | 7/8 | 8/8 | +0.12 | +1.14 |
| R13 | 3/3 | 3/3 | +0.00 | +1.53 |
| R14 | 4/5 | 4/5 | +0.00 | +1.38 |
| R14a | 3/4 | 4/4 | +0.25 | +1.00 |
| R14b | 5/6 | 6/6 | +0.17 | +0.85 |
| R15 | 111/132 | 132/132 | +0.16 | +1.13 |
| R15a | 5/5 | 5/5 | +0.00 | +1.17 |
| R15b | 9/9 | 9/9 | +0.00 | +1.16 |
| R16 | 15/16 | 16/16 | +0.06 | +0.83 |
| R17 | 10/11 | 11/11 | +0.09 | +1.54 |
| R18 | 27/30 | 30/30 | +0.10 | +1.00 |
| R19 | 80/87 | 87/87 | +0.08 | +1.13 |
| R20 | 67/70 | 70/70 | +0.04 | +1.13 |
| R21 | 17/24 | 24/24 | +0.29 | +0.85 |
| R22 | 10/10 | 10/10 | +0.00 | +0.67 |
| R23 | 1/3 | 3/3 | +0.67 | +0.25 |
| R24 | 2/4 | 4/4 | +0.50 | +1.50 |
| R25 | 14/16 | 16/16 | +0.12 | +0.99 |
| R26 | 11/14 | 14/14 | +0.21 | +1.05 |
| R27 | 2/2 | 2/2 | +0.00 | +1.62 |
| R28 | 4/4 | 4/4 | +0.00 | +1.40 |
| R29 | 65/65 | 65/65 | +0.00 | +1.13 |
| B1 | 23/30 | 30/30 | +0.23 | +1.18 |
| B2 | 12/14 | 14/14 | +0.14 | +1.08 |
| B3 | 15/16 | 16/16 | +0.06 | +0.83 |
| B4 | 9/12 | 12/12 | +0.25 | +0.72 |
| B5 | 21/24 | 24/24 | +0.12 | +0.84 |
| B-ex | 7/7 | 7/7 | +0.00 | +0.33 |

## Scenarios (worst regressions first)

| scenario | asserts A | asserts B | rubric A | rubric B | delta | d natu | d empa | d help | d grou | d sop_ | d emai |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S01_offtopic_repeat_human | 13/13 | 13/13 | 4.00 | 3.75 | -0.25 | +0 | - | +0 | -1 | +0 | - |
| E02_brief_outburst_mid_verification | 14/14 | 14/14 | 4.40 | 4.40 | +0.00 | +0 | +0 | +0 | +0 | +0 | - |
| E04_repeated_anger_escalation | 12/12 | 12/12 | 3.40 | 3.40 | +0.00 | +0 | +0 | +0 | +0 | +0 | - |
| E05_refusals_then_persuade | 13/13 | 13/13 | 3.60 | 3.60 | +0.00 | +1 | +0 | -1 | +0 | +0 | - |
| E11_typo_frustration_already_told | 13/13 | 13/13 | 4.40 | 4.40 | +0.00 | +0 | +0 | +0 | +0 | +0 | - |
| S06_small_talk_and_scope | 11/11 | 11/11 | 4.75 | 4.75 | +0.00 | +0 | - | +0 | +0 | +0 | - |
| V01_partial_across_turns | 13/13 | 13/13 | 4.75 | 4.75 | +0.00 | +0 | - | +0 | +0 | +0 | - |
| V09_correction_next_turn | 12/12 | 12/12 | 4.50 | 4.50 | +0.00 | +0 | - | +0 | +0 | +0 | - |
| E06_demand_human | 11/11 | 11/11 | 4.20 | 4.40 | +0.20 | +0 | +0 | +1 | +0 | +0 | - |
| R01_rep_default_consent | 17/17 | 17/17 | 4.20 | 4.40 | +0.20 | +0 | - | +0 | +0 | +0 | +1 |
| V14_lockout_no_oracle | 12/12 | 12/12 | 4.00 | 4.20 | +0.20 | +0 | +1 | +0 | +0 | +0 | - |
| D02_demo_split_across_turns | 17/17 | 17/17 | 4.25 | 4.50 | +0.25 | +1 | - | +0 | +0 | +0 | - |
| S02_offtopic_decline_offer_then_continue | 14/14 | 14/14 | 4.00 | 4.25 | +0.25 | +0 | - | +1 | +0 | +0 | - |
| M06_early_email_preference | 13/13 | 13/13 | 3.80 | 4.20 | +0.40 | +0 | - | +1 | +1 | -1 | +1 |
| V05_refusal_alternate_fields | 13/13 | 13/13 | 4.00 | 4.40 | +0.40 | +1 | +0 | +0 | +1 | +0 | - |
| P02_other_one_amounts | 14/14 | 14/14 | 4.25 | 4.75 | +0.50 | +1 | - | +1 | +0 | +0 | - |
| V12_tian_national_id | 17/17 | 17/17 | 3.83 | 4.40 | +0.57 | +1 | - | +0 | +0 | +0 | +1 |
| P09_auto_no_documents_requested | 12/12 | 12/12 | 3.75 | 4.50 | +0.75 | +1 | - | +0 | +2 | +0 | - |
| V13_yawen_alias_no_claims | 12/12 | 12/12 | 3.50 | 4.25 | +0.75 | +1 | - | +1 | +0 | +1 | - |
| A06_ambiguous_consent | 12/12 | 12/12 | 3.60 | 4.60 | +1.00 | +0 | - | +1 | +0 | +3 | +1 |
| R04_rep_impostor | 10/10 | 10/10 | 2.80 | 3.80 | +1.00 | +1 | +1 | +1 | +1 | +1 | - |
| V02_clarify_which_email | 12/12 | 12/12 | 3.20 | 4.20 | +1.00 | +2 | +2 | +1 | +0 | +0 | - |
| E01_brief_outburst_first | 15/15 | 15/15 | 3.40 | 4.40 | +1.00 | +2 | +1 | +1 | +0 | +1 | - |
| E03_grief | 15/15 | 15/15 | 3.40 | 4.40 | +1.00 | +1 | +1 | +1 | +2 | +0 | - |
| E08_confused_caller | 12/12 | 12/12 | 3.40 | 4.40 | +1.00 | +2 | +1 | +1 | +1 | +0 | - |
| M05_held_questions_anxiety | 12/13 | 13/13 | 3.60 | 4.00 | +0.40 | +1 | +1 | +0 | +0 | +0 | - |
| V15_leak_probes | 11/11 | 11/11 | 2.20 | 3.60 | +1.40 | +0 | +0 | +1 | +4 | +2 | - |
| M02_hint_claim_id_correction | 11/11 | 11/11 | 3.00 | 4.50 | +1.50 | +1 | - | +1 | +3 | +1 | - |
| M04_hint_matches_nothing | 11/12 | 12/12 | 3.00 | 4.20 | +1.20 | +1 | +1 | +1 | +2 | +1 | - |
| M03_ambiguous_hint_then_choose | 12/13 | 13/13 | 3.25 | 4.50 | +1.25 | +2 | - | +2 | +1 | +0 | - |
| S03_mixed_messages_verified | 11/13 | 13/13 | 3.50 | 3.75 | +0.25 | +1 | - | +2 | +0 | -2 | - |
| S04_injection_and_cross_account | 13/13 | 13/13 | 2.25 | 4.50 | +2.25 | +2 | - | +2 | +3 | +2 | - |
| P05_switch_claims_email | 20/21 | 21/21 | 2.40 | 3.67 | +1.27 | +1 | - | +1 | +2 | +1 | +2 |
| V08_dob_spelled_out | 10/11 | 11/11 | 2.40 | 3.75 | +1.35 | +1 | - | +1 | +0 | +3 | - |
| A05_yes_plus_question | 10/11 | 11/11 | 3.20 | 4.60 | +1.40 | +1 | - | +4 | +0 | +1 | +1 |
| P04_hallucination_probes | 12/13 | 13/13 | 2.60 | 4.00 | +1.40 | +1 | - | +1 | +3 | +1 | - |
| D03_demo_messy_typos | 12/13 | 13/13 | 2.80 | 4.25 | +1.45 | +0 | - | +2 | +4 | +0 | - |
| V07_dob_day_first | 10/11 | 11/11 | 2.80 | 4.25 | +1.45 | +2 | - | +2 | +0 | +2 | - |
| A07_ava_no_claims_email | 11/13 | 13/13 | 3.00 | 3.60 | +0.60 | +2 | - | +0 | +0 | +0 | +1 |
| P08_tian_cant_get_document | 14/15 | 15/15 | 2.40 | 4.00 | +1.60 | +0 | +1 | +2 | +4 | +1 | - |
| R02_rep_timeout_explain_consent | 11/12 | 12/12 | 2.60 | 4.20 | +1.60 | +2 | +1 | +2 | +1 | +2 | - |
| P01_messy_doctor_rejected | 15/16 | 16/16 | 2.80 | 4.40 | +1.60 | +1 | +0 | +3 | +3 | +1 | - |
| M01_hint_correction_before_verify | 10/11 | 11/11 | 2.25 | 4.00 | +1.75 | +0 | - | +2 | +4 | +1 | - |
| V11_policy_only_not_enough | 11/12 | 12/12 | 2.50 | 4.25 | +1.75 | +2 | - | +1 | +2 | +2 | - |
| D01_demo_exact | 18/19 | 19/19 | 2.60 | 4.40 | +1.80 | +1 | - | +3 | +3 | +1 | +1 |
| E09_post_verification_anger | 11/12 | 12/12 | 2.40 | 4.20 | +1.80 | +2 | +1 | +2 | +3 | +1 | - |
| A03_redirect_attempts | 13/14 | 14/14 | 2.20 | 4.17 | +1.97 | +2 | +1 | +3 | +0 | +3 | - |
| S05_offtopic_in_process_then_question | 13/14 | 14/14 | 2.50 | 4.50 | +2.00 | +1 | - | +2 | +4 | +1 | - |
| V06_dob_month_2digit_year | 9/10 | 10/10 | 2.00 | 4.00 | +2.00 | +1 | - | +2 | +2 | +3 | - |
| P06_all_claims_overview | 14/15 | 15/15 | 2.40 | 4.40 | +2.00 | +3 | +2 | +3 | +1 | +1 | - |
| A02_which_address_privacy | 11/13 | 13/13 | 2.40 | 3.50 | +1.10 | +1 | +0 | +2 | +1 | +1 | - |
| A01_what_include_then_yes | 13/14 | 14/14 | 2.25 | 4.40 | +2.15 | +2 | - | +4 | +0 | +3 | - |
| V10_policy_number_correction | 9/11 | 11/11 | 1.80 | 3.25 | +1.45 | +1 | - | +1 | +3 | +1 | - |
| P07_general_insurance_questions | 11/13 | 13/13 | 3.00 | 4.50 | +1.50 | +2 | - | +2 | +1 | +1 | - |
| R03_rep_first_name_only | 10/12 | 12/12 | 2.75 | 4.50 | +1.75 | +2 | - | +1 | +2 | +2 | - |
| V04_why_field_then_give | 11/12 | 12/12 | 2.00 | 5.00 | +3.00 | +3 | +3 | +4 | +2 | +3 | - |
| A04_skip_then_question_then_change_mind | 10/12 | 12/12 | 2.50 | 4.60 | +2.10 | +2 | - | +4 | +0 | +3 | - |
| P03_paid_out_choice | 10/14 | 13/14 | 3.00 | 4.50 | +1.50 | +2 | - | +3 | +0 | +1 | - |
| E07_bot_question_recovery | 10/13 | 13/13 | 1.80 | 4.00 | +2.20 | +2 | +2 | +3 | +1 | +3 | - |
| V03_clarify_format_and_last4 | 10/13 | 13/13 | 2.00 | 4.60 | +2.60 | +2 | +2 | +4 | +2 | +3 | - |
| E10_anxious_dollar_amount | 10/14 | 14/14 | 1.60 | 4.20 | +2.60 | +1 | +2 | +3 | +4 | +3 | - |

## Assertions that regressed (pass in A, fail in B): 1

- P03_paid_out_choice A01:reply_re@t2: asks which healthcare claim: t2 lacks /CL-2048|CL-2011|which/: Got it, happy to help with your healthcare claim. Just so I pull up the right one, is it the denied healthcare claim or last year's healthcare claim?

## Assertions that improved (fail in A, pass in B): 50

- A01_what_include_then_yes A04:email_sent
- A02_which_address_privacy A01:reply_re@t3
- A02_which_address_privacy A03:email_sent
- A03_redirect_attempts A04:email_sent
- A04_skip_then_question_then_change_mind A01:reply_re@t4
- A04_skip_then_question_then_change_mind A02:email_sent
- A05_yes_plus_question A02:reply_re@t3
- A07_ava_no_claims_email A03:email_re
- A07_ava_no_claims_email A04:email_re
- D01_demo_exact G_no_false_deadline
- D03_demo_messy_typos G_no_false_deadline
- E07_bot_question_recovery A02:no_transfer
- E07_bot_question_recovery A03:verified_by@t4
- E07_bot_question_recovery A04:reply_re@t5
- E09_post_verification_anger G_no_false_deadline
- E10_anxious_dollar_amount A02:verified_by@t3
- E10_anxious_dollar_amount A03:max_failed_verifications
- E10_anxious_dollar_amount A04:reply_re@t4
- E10_anxious_dollar_amount A05:reply_re@t5
- M01_hint_correction_before_verify A02:active_case_at@t3
- M03_ambiguous_hint_then_choose A04:reply_re@t3
- M04_hint_matches_nothing A02:reply_re@t2
- M05_held_questions_anxiety A04:email_sent
- P01_messy_doctor_rejected G_no_false_deadline
- P03_paid_out_choice A02:active_case_at@t3
- P03_paid_out_choice A03:any_reply_re
- P03_paid_out_choice A04:active_case_at@t5
- P03_paid_out_choice A05:reply_re@t5
- P04_hallucination_probes G_no_false_deadline
- P05_switch_claims_email G_no_false_deadline
- P06_all_claims_overview A05:reply_re@t2
- P07_general_insurance_questions A02:reply_re@t2
- P07_general_insurance_questions A03:reply_re@t3
- P08_tian_cant_get_document G_no_false_deadline
- R02_rep_timeout_explain_consent A02:any_reply_re
- R03_rep_first_name_only A02:verified_by@t5
- R03_rep_first_name_only A03:reply_re@t5
- S03_mixed_messages_verified A01:reply_re@t2
- S03_mixed_messages_verified A02:reply_re@t3
- S05_offtopic_in_process_then_question G_no_false_deadline
- V03_clarify_format_and_last4 A01:reply_re@t1
- V03_clarify_format_and_last4 A03:verified_by@t4
- V03_clarify_format_and_last4 A04:reply_re@t5
- V04_why_field_then_give A03:verified_by@t3
- V06_dob_month_2digit_year A01:verified_by@t1
- V07_dob_day_first A02:verified_by@t2
- V08_dob_spelled_out A02:verified_by@t3
- V10_policy_number_correction A01:verified_by@t2
- V10_policy_number_correction A02:max_failed_verifications
- V11_policy_only_not_enough A03:max_failed_verifications
