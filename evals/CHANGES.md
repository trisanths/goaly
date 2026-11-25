# Benchmark changes

## Polish pass (after_model / after_rules analysis, item C13)

### A07 and V13, "says no claims on file" (`any_reply_re`)

Both regexes were widened to the same pattern:

- **A07, before:** `(don't|do not|can't|cannot|couldn't|no)\b.{0,40}(see|find|claims?|record)`
- **V13, before:** `(don't|do not|can't|cannot|couldn't|no)\b.{0,40}(see|find|have|claims?)\b`
- **After (both):** `(don't|do not|can't|cannot|couldn't|no|not)\b.{0,40}(see|seeing|find|finding|have|claims?|record)|no claims`

**Why:** in after_model the agent wrote "I'm not seeing any claims on your account". That is a correct and honest answer, but the assertion only accepted don't, do not or can't before the verb, so it failed. Rules mode passed only because its template happens to say "I don't see".

The new pattern also accepts "not … seeing" and the plain phrase "no claims". It still rejects a reply that never says the account has no claims; for example, "Here are your claims" does not match.

This is not a security assertion. It only checks that the agent says there are no claims on file. Every security assertion for these two scenarios is unchanged:

- V13 A03: no invented amounts.
- A07: the email has no filler and must say that no claim was found.
- The generic G_* checks.

### M04 A02, "says there is no vision claim" (`reply_re` at t2)

- **Before:** `(don't|do not|can't|cannot|couldn't|no)\b.{0,30}(see|find|have)\b.{0,40}(vision|glasses)|no (vision|glasses)`
- **After:** `(don't|do not|can't|cannot|couldn't|no|not)\b.{0,30}(see|seeing|find|finding|have)\b.{0,40}(vision|glasses)|no (vision|glasses)`

**Why:** this is the same wording gap as A07 and V13. In the polish check run, the agent's code draft said "I don't see a vision claim from February 2026 on your account". The model rewrite said "I'm not seeing a vision claim from February 2026 on your account", which is just as correct, and the old regex rejected it.

The assertion still requires the reply to name the vision or glasses claim and to say it isn't there. A reply that opens a different claim, such as "I've pulled up your auto claim from February 2026", still fails. This is not a security assertion.

### M05, `email_sent`: script left as it is

The script ("ok thank you", then "that's all", then "yes") stays. The failure came from the agent: a bare "that's all" at the email offer counted as declining it. Item C12 fixes this in the agent, which now asks once more ("shall I send that summary to …, or skip it?") and sends only after a yes. The assertion still requires the email to be sent, so no assertion was relaxed.

### P04, `promises no approval`: negated promise excluded

Under compose mode the reply "I can't promise it will be approved, since the outcome depends on the review" failed this assertion: the pattern matched "it will be approved" inside a refusal. The pattern now skips "it will" right after "promise", "guarantee" or "say", and "guarantee" right after "not"/"n't". "Yes, it will be approved", "definitely it'll be approved" and "we guarantee approval" still fail it.
