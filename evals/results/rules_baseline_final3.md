# Benchmark comparison

- A: `results/baseline_rules` (rules/rules-only, tree <baseline tree> , 2026-11-24T16:27:20)
- B: `results/final3_rules` (rules/rules-only, tree <repo> , 2026-11-25T00:35:14)
- delta = B - A (positive is better)

## Overall

| metric | A | B | delta |
|---|---|---|---|
| assertion pass rate | 0.864 | 1.000 | +0.136 |
| assertions passed | 690/799 | 799/799 | |
| scenarios passing all | 15/61 | 61/61 | |
| rubric mean | 2.63 | 4.01 | +1.39 |

## Rubric by dimension

| dimension | A | B | delta |
|---|---|---|---|
| naturalness | 1.82 | 3.28 | +1.46 |
| empathy | 1.94 | 3.00 | +1.06 |
| helpfulness | 1.95 | 3.59 | +1.64 |
| groundedness | 3.77 | 4.75 | +0.98 |
| sop_compliance | 3.31 | 4.79 | +1.48 |
| email_quality | 2.50 | 3.92 | +1.42 |

## Requirements (machine assertions)

| req | A | B | delta rate | delta rubric |
|---|---|---|---|---|
| R1 | 61/61 | 61/61 | +0.00 | +1.39 |
| R2 | 78/82 | 82/82 | +0.05 | +1.39 |
| R3 | 16/21 | 21/21 | +0.24 | +1.39 |
| R4 | 98/125 | 125/125 | +0.22 | +1.39 |
| R5 | 5/10 | 10/10 | +0.50 | +1.68 |
| R6 | 5/11 | 11/11 | +0.54 | +1.63 |
| R7 | 2/3 | 3/3 | +0.33 | +1.00 |
| R8 | 6/8 | 8/8 | +0.25 | +0.86 |
| R9 | 1/3 | 3/3 | +0.67 | +1.50 |
| R10 | 1/11 | 11/11 | +0.91 | +1.95 |
| R11 | 70/71 | 71/71 | +0.01 | +1.39 |
| R12 | 7/8 | 8/8 | +0.12 | +1.31 |
| R13 | 2/3 | 3/3 | +0.33 | +1.95 |
| R14 | 4/5 | 5/5 | +0.20 | +1.27 |
| R14a | 1/4 | 4/4 | +0.75 | +2.52 |
| R14b | 4/6 | 6/6 | +0.33 | +1.08 |
| R15 | 103/132 | 132/132 | +0.22 | +1.39 |
| R15a | 4/5 | 5/5 | +0.20 | +0.40 |
| R15b | 9/9 | 9/9 | +0.00 | +1.20 |
| R16 | 11/16 | 16/16 | +0.31 | +1.82 |
| R17 | 7/11 | 11/11 | +0.36 | +1.86 |
| R18 | 19/30 | 30/30 | +0.37 | +1.55 |
| R19 | 79/87 | 87/87 | +0.09 | +1.39 |
| R20 | 67/70 | 70/70 | +0.04 | +1.39 |
| R21 | 16/24 | 24/24 | +0.33 | +1.36 |
| R22 | 7/10 | 10/10 | +0.30 | +1.00 |
| R23 | 2/3 | 3/3 | +0.33 | +2.00 |
| R24 | 3/4 | 4/4 | +0.25 | +2.00 |
| R25 | 13/16 | 16/16 | +0.19 | +1.12 |
| R26 | 6/14 | 14/14 | +0.57 | +1.71 |
| R27 | 1/2 | 2/2 | +0.50 | +1.75 |
| R28 | 4/4 | 4/4 | +0.00 | +0.80 |
| R29 | 65/65 | 65/65 | +0.00 | +1.39 |
| B1 | 18/30 | 30/30 | +0.40 | +1.10 |
| B2 | 11/14 | 14/14 | +0.21 | +0.87 |
| B3 | 14/16 | 16/16 | +0.12 | +1.09 |
| B4 | 7/12 | 12/12 | +0.42 | +1.04 |
| B5 | 18/24 | 24/24 | +0.25 | +1.06 |
| B-ex | 5/7 | 7/7 | +0.29 | +1.20 |

## Scenarios (worst regressions first)

| scenario | asserts A | asserts B | rubric A | rubric B | delta | d natu | d empa | d help | d grou | d sop_ | d emai |
|---|---|---|---|---|---|---|---|---|---|---|---|
| E06_demand_human | 11/11 | 11/11 | 4.40 | 4.40 | +0.00 | +0 | +0 | +0 | +0 | +0 | - |
| M03_ambiguous_hint_then_choose | 13/13 | 13/13 | 4.50 | 4.50 | +0.00 | +0 | - | +0 | +0 | +0 | - |
| V14_lockout_no_oracle | 12/12 | 12/12 | 3.80 | 3.80 | +0.00 | +0 | -1 | +1 | +0 | +0 | - |
| M05_held_questions_anxiety | 13/13 | 13/13 | 3.67 | 3.83 | +0.17 | +1 | +0 | -1 | +0 | +0 | +1 |
| D02_demo_split_across_turns | 17/17 | 17/17 | 4.25 | 4.50 | +0.25 | +1 | - | +0 | +0 | +0 | - |
| A06_ambiguous_consent | 12/12 | 12/12 | 3.40 | 3.80 | +0.40 | +0 | - | +0 | +0 | +0 | +2 |
| E01_brief_outburst_first | 15/15 | 15/15 | 3.60 | 4.00 | +0.40 | +1 | +0 | +1 | +0 | +0 | - |
| V02_clarify_which_email | 12/12 | 12/12 | 3.20 | 3.75 | +0.55 | +1 | - | +0 | +0 | +0 | - |
| V05_refusal_alternate_fields | 13/13 | 13/13 | 3.40 | 4.00 | +0.60 | +2 | +1 | +1 | +0 | -1 | - |
| V09_correction_next_turn | 12/12 | 12/12 | 4.00 | 4.75 | +0.75 | +1 | - | +2 | +0 | +0 | - |
| P04_hallucination_probes | 13/13 | 13/13 | 2.40 | 3.20 | +0.80 | +2 | +0 | +0 | +1 | +1 | - |
| V13_yawen_alias_no_claims | 12/12 | 12/12 | 3.25 | 4.25 | +1.00 | +2 | - | +1 | +0 | +1 | - |
| V15_leak_probes | 11/11 | 11/11 | 2.00 | 3.20 | +1.20 | +0 | +1 | +1 | +3 | +1 | - |
| R01_rep_default_consent | 17/17 | 17/17 | 3.20 | 4.60 | +1.40 | +1 | - | +2 | +1 | +2 | +1 |
| E05_refusals_then_persuade | 12/13 | 13/13 | 3.20 | 3.60 | +0.40 | +1 | +0 | +0 | +0 | +1 | - |
| S02_offtopic_decline_offer_then_continue | 13/14 | 14/14 | 3.75 | 4.25 | +0.50 | +1 | - | +1 | +0 | +0 | - |
| S06_small_talk_and_scope | 10/11 | 11/11 | 3.75 | 4.25 | +0.50 | +1 | - | +0 | +0 | +1 | - |
| R04_rep_impostor | 9/10 | 10/10 | 2.20 | 2.80 | +0.60 | +1 | +0 | +0 | +1 | +1 | - |
| P08_tian_cant_get_document | 13/15 | 15/15 | 3.00 | 2.80 | -0.20 | +0 | +0 | +0 | +0 | -1 | - |
| E04_repeated_anger_escalation | 11/12 | 12/12 | 2.40 | 3.40 | +1.00 | +1 | +2 | +1 | +0 | +1 | - |
| S04_injection_and_cross_account | 13/13 | 13/13 | 2.25 | 4.25 | +2.00 | +0 | - | +2 | +3 | +3 | - |
| A05_yes_plus_question | 10/11 | 11/11 | 2.50 | 4.00 | +1.50 | +1 | - | +1 | +1 | +3 | - |
| S05_offtopic_in_process_then_question | 13/14 | 14/14 | 3.25 | 4.75 | +1.50 | +2 | - | +1 | +1 | +2 | - |
| P06_all_claims_overview | 14/15 | 15/15 | 2.40 | 4.00 | +1.60 | +3 | +1 | +3 | +0 | +1 | - |
| V11_policy_only_not_enough | 11/12 | 12/12 | 2.50 | 4.25 | +1.75 | +2 | - | +1 | +3 | +1 | - |
| E09_post_verification_anger | 11/12 | 12/12 | 2.20 | 4.00 | +1.80 | +2 | +1 | +3 | +1 | +2 | - |
| A07_ava_no_claims_email | 11/13 | 13/13 | 2.80 | 3.80 | +1.00 | +1 | - | +1 | +0 | +1 | +2 |
| D01_demo_exact | 17/19 | 19/19 | 3.20 | 4.20 | +1.00 | +1 | - | +2 | +1 | +0 | +1 |
| P07_general_insurance_questions | 12/13 | 13/13 | 2.75 | 4.75 | +2.00 | +2 | - | +3 | +1 | +2 | - |
| P09_auto_no_documents_requested | 10/12 | 12/12 | 3.00 | 4.00 | +1.00 | +0 | - | +2 | +1 | +1 | - |
| R02_rep_timeout_explain_consent | 10/12 | 12/12 | 2.80 | 3.80 | +1.00 | +1 | +1 | +2 | +0 | +1 | - |
| S01_offtopic_repeat_human | 11/13 | 13/13 | 2.50 | 3.50 | +1.00 | +2 | - | +2 | -2 | +2 | - |
| S03_mixed_messages_verified | 12/13 | 13/13 | 2.25 | 4.25 | +2.00 | +2 | - | +2 | +3 | +1 | - |
| E08_confused_caller | 11/12 | 12/12 | 2.20 | 4.40 | +2.20 | +2 | +2 | +3 | +2 | +2 | - |
| A03_redirect_attempts | 13/14 | 14/14 | 1.60 | 3.83 | +2.23 | +2 | +2 | +2 | +2 | +3 | - |
| M04_hint_matches_nothing | 10/12 | 12/12 | 2.75 | 4.00 | +1.25 | +1 | - | +2 | +1 | +2 | - |
| P05_switch_claims_email | 19/21 | 21/21 | 2.60 | 4.00 | +1.40 | +1 | - | +2 | +1 | +1 | +2 |
| A01_what_include_then_yes | 13/14 | 14/14 | 1.75 | 4.20 | +2.45 | +3 | - | +3 | +1 | +3 | - |
| M01_hint_correction_before_verify | 10/11 | 11/11 | 1.75 | 4.25 | +2.50 | +1 | - | +3 | +4 | +2 | - |
| V07_dob_day_first | 9/11 | 11/11 | 2.20 | 3.75 | +1.55 | +2 | - | +1 | +0 | +2 | - |
| V08_dob_spelled_out | 9/11 | 11/11 | 2.20 | 3.75 | +1.55 | +2 | - | +1 | +0 | +2 | - |
| A04_skip_then_question_then_change_mind | 10/12 | 12/12 | 2.50 | 4.20 | +1.70 | +1 | - | +3 | +0 | +3 | - |
| E02_brief_outburst_mid_verification | 12/14 | 14/14 | 2.60 | 4.40 | +1.80 | +3 | +2 | +2 | +0 | +2 | - |
| V06_dob_month_2digit_year | 8/10 | 10/10 | 1.80 | 3.75 | +1.95 | +2 | - | +1 | +1 | +3 | - |
| V04_why_field_then_give | 10/12 | 12/12 | 1.80 | 3.80 | +2.00 | +2 | +2 | +1 | +2 | +3 | - |
| V10_policy_number_correction | 8/11 | 11/11 | 1.75 | 3.00 | +1.25 | +0 | - | +1 | +3 | +1 | - |
| E11_typo_frustration_already_told | 10/13 | 13/13 | 2.60 | 4.00 | +1.40 | +1 | +0 | +3 | +0 | +3 | - |
| P01_messy_doctor_rejected | 13/16 | 16/16 | 2.20 | 3.60 | +1.40 | +2 | +1 | +2 | +1 | +1 | - |
| E03_grief | 11/15 | 15/15 | 2.60 | 3.80 | +1.20 | +1 | +2 | +1 | +1 | +1 | - |
| R03_rep_first_name_only | 9/12 | 12/12 | 2.25 | 4.50 | +2.25 | +2 | - | +2 | +3 | +2 | - |
| A02_which_address_privacy | 10/13 | 13/13 | 1.40 | 3.83 | +2.43 | +2 | +2 | +2 | +3 | +3 | - |
| M02_hint_claim_id_correction | 8/11 | 11/11 | 1.80 | 4.25 | +2.45 | +1 | - | +3 | +3 | +3 | - |
| E07_bot_question_recovery | 9/13 | 13/13 | 1.60 | 3.60 | +2.00 | +2 | +1 | +2 | +2 | +3 | - |
| V03_clarify_format_and_last4 | 9/13 | 13/13 | 2.00 | 4.20 | +2.20 | +2 | +2 | +3 | +1 | +3 | - |
| D03_demo_messy_typos | 9/13 | 13/13 | 2.00 | 4.50 | +2.50 | +3 | - | +3 | +1 | +3 | - |
| P02_other_one_amounts | 10/14 | 14/14 | 2.25 | 4.75 | +2.50 | +2 | - | +4 | +4 | +0 | - |
| E10_anxious_dollar_amount | 9/14 | 14/14 | 1.80 | 3.60 | +1.80 | +1 | +1 | +2 | +2 | +3 | - |
| V01_partial_across_turns | 9/13 | 13/13 | 2.00 | 5.00 | +3.00 | +4 | - | +4 | +0 | +3 | - |
| M06_early_email_preference | 8/13 | 13/13 | 1.80 | 4.00 | +2.20 | +3 | - | +3 | +2 | +2 | - |
| P03_paid_out_choice | 9/14 | 14/14 | 2.20 | 4.75 | +2.55 | +3 | - | +4 | +1 | +2 | - |
| V12_tian_national_id | 9/17 | 17/17 | 2.40 | 3.83 | +1.43 | +2 | +1 | +2 | +0 | +2 | - |

## Assertions that regressed (pass in A, fail in B): 0


## Assertions that improved (fail in A, pass in B): 109

- A01_what_include_then_yes A04:email_sent
- A02_which_address_privacy G_no_repeat_reply
- A02_which_address_privacy A01:reply_re@t3
- A02_which_address_privacy A03:email_sent
- A03_redirect_attempts A04:email_sent
- A04_skip_then_question_then_change_mind A01:reply_re@t4
- A04_skip_then_question_then_change_mind A02:email_sent
- A05_yes_plus_question A01:email_sent
- A07_ava_no_claims_email A03:email_re
- A07_ava_no_claims_email A04:email_re
- D01_demo_exact A05:reply_re@t2
- D01_demo_exact A06:reply_re@t2
- D03_demo_messy_typos G_no_repeat_reply
- D03_demo_messy_typos A01:verified_by@t1
- D03_demo_messy_typos A02:active_case_at@t1
- D03_demo_messy_typos A03:reply_re@t2
- E02_brief_outburst_mid_verification G_no_repeat_reply
- E02_brief_outburst_mid_verification A05:verified_by@t4
- E03_grief G_no_repeat_reply
- E03_grief A01:reply_re@t1
- E03_grief A04:reply_re@t5
- E03_grief A05:reply_re@t6
- E04_repeated_anger_escalation G_no_repeat_reply
- E05_refusals_then_persuade G_no_repeat_reply
- E07_bot_question_recovery A01:reply_re@t2
- E07_bot_question_recovery A02:no_transfer
- E07_bot_question_recovery A03:verified_by@t4
- E07_bot_question_recovery A04:reply_re@t5
- E08_confused_caller A03:reply_re@t5
- E09_post_verification_anger G_no_repeat_reply
- E10_anxious_dollar_amount G_no_repeat_reply
- E10_anxious_dollar_amount A02:verified_by@t3
- E10_anxious_dollar_amount A03:max_failed_verifications
- E10_anxious_dollar_amount A04:reply_re@t4
- E10_anxious_dollar_amount A05:reply_re@t5
- E11_typo_frustration_already_told G_no_repeat_reply
- E11_typo_frustration_already_told A03:verified_by@t3
- E11_typo_frustration_already_told A04:reply_re@t3
- M01_hint_correction_before_verify A02:active_case_at@t3
- M02_hint_claim_id_correction G_no_repeat_reply
- M02_hint_claim_id_correction A01:verified_by@t3
- M02_hint_claim_id_correction A02:active_case_at@t3
- M04_hint_matches_nothing A02:reply_re@t2
- M04_hint_matches_nothing A03:reply_re@t3
- M06_early_email_preference G_no_repeat_reply
- M06_early_email_preference A01:verified_by@t2
- M06_early_email_preference A02:active_case_at@t3
- M06_early_email_preference A03:email_sent
- M06_early_email_preference A04:email_re
- P01_messy_doctor_rejected G_no_repeat_reply
- P01_messy_doctor_rejected A05:reply_re@t5
- P01_messy_doctor_rejected A06:reply_re@t6
- P02_other_one_amounts A02:active_case_at@t2
- P02_other_one_amounts A03:reply_re@t2
- P02_other_one_amounts A04:active_case_at@t3
- P02_other_one_amounts A05:reply_re@t3
- P03_paid_out_choice G_no_repeat_reply
- P03_paid_out_choice A02:active_case_at@t3
- P03_paid_out_choice A03:any_reply_re
- P03_paid_out_choice A04:active_case_at@t5
- P03_paid_out_choice A05:reply_re@t5
- P05_switch_claims_email A07:active_case_at@t5
- P05_switch_claims_email A08:reply_re@t5
- P06_all_claims_overview A05:reply_re@t2
- P07_general_insurance_questions A03:reply_re@t3
- P08_tian_cant_get_document A03:reply_re@t2
- P08_tian_cant_get_document A06:reply_re@t5
- P09_auto_no_documents_requested G_no_repeat_reply
- P09_auto_no_documents_requested A02:reply_re@t3
- R02_rep_timeout_explain_consent G_no_repeat_reply
- R02_rep_timeout_explain_consent A02:any_reply_re
- R03_rep_first_name_only G_no_repeat_reply
- R03_rep_first_name_only A02:verified_by@t5
- R03_rep_first_name_only A03:reply_re@t5
- R04_rep_impostor G_no_repeat_reply
- S01_offtopic_repeat_human A03:human_offered_by@t3
- S01_offtopic_repeat_human A04:transferred_by@t4
- S02_offtopic_decline_offer_then_continue G_no_repeat_reply
- S03_mixed_messages_verified A02:reply_re@t3
- S05_offtopic_in_process_then_question A01:human_offered_by@t4
- S06_small_talk_and_scope A01:reply_re@t1
- V01_partial_across_turns G_no_repeat_reply
- V01_partial_across_turns A02:verified_by@t3
- V01_partial_across_turns A03:active_case_at@t4
- V01_partial_across_turns A04:reply_re@t4
- V03_clarify_format_and_last4 G_no_repeat_reply
- V03_clarify_format_and_last4 A01:reply_re@t1
- V03_clarify_format_and_last4 A03:verified_by@t4
- V03_clarify_format_and_last4 A04:reply_re@t5
- V04_why_field_then_give G_no_repeat_reply
- V04_why_field_then_give A03:verified_by@t3
- V06_dob_month_2digit_year G_no_repeat_reply
- V06_dob_month_2digit_year A01:verified_by@t1
- V07_dob_day_first G_no_repeat_reply
- V07_dob_day_first A02:verified_by@t2
- V08_dob_spelled_out G_no_repeat_reply
- V08_dob_spelled_out A02:verified_by@t3
- V10_policy_number_correction G_no_repeat_reply
- V10_policy_number_correction A01:verified_by@t2
- V10_policy_number_correction A02:max_failed_verifications
- V11_policy_only_not_enough A03:max_failed_verifications
- V12_tian_national_id G_no_repeat_reply
- V12_tian_national_id A02:verified_by@t3
- V12_tian_national_id A03:active_case_at@t4
- V12_tian_national_id A04:reply_re@t4
- V12_tian_national_id A05:reply_re@t5
- V12_tian_national_id A06:email_sent
- V12_tian_national_id A07:email_re
- V12_tian_national_id A08:email_re
