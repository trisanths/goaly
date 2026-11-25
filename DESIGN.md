# Design

## The one rule

The model interprets and phrases. Code decides.

Every turn goes through the same five steps:

1. Read the message into typed fields.
2. Write anything useful into memory, whatever the phase.
3. The current phase's handler picks the acts.
4. Templates render a correct draft.
5. The model may reword the draft, and the guard decides which version is sent.

The model is never asked "what phase are we in?" or "is this person verified?". It's only asked "what did the caller say?" and "how would you phrase this?". That split is the whole design: the parts a regulator or a security review cares about are deterministic and testable, and the parts a caller notices (understanding and tone) get the model's flexibility.

## How much freedom each phase gets

| Phase | Strict (code) | Free (model) |
| --- | --- | --- |
| VERIFY_ID | Three identity fields that match exactly one record, with nothing conflicting. Claim tools are refused until then. The reply never names the field that failed. Three failed attempts lock and transfer. | Reading messy answers: partial answers, corrections, dates in any format, names in either order, ASR aliases, refusals, questions about the step itself. Empathetic wording. |
| RESOLVE_INTENT | Which claims belong to the caller, and which one the hints actually fit. A claim on someone else's account doesn't exist for this caller. | Turning "my denied healthcare claim from January" into hints. Picking from a list ("the second one", "the other one"). |
| PROCESS_CASE | The fixed set of paths: status, denial, appeal, documents, next steps, payment, list, general, and a request to change details on file (which only a representative can make). Every number, date and claim ID must come from the record; whether a deadline has passed is computed. | Interpreting the question, and answering free-form questions from a facts packet built from that one claim and the guideline fixture. |
| POST_PROCESS | The email goes only after an explicit yes, only to the address on file, at most once, and its body is built from the session record. | Phrasing the offer and answering questions about it. |

Asking for a human works in every phase. Off-topic handling, general insurance questions and distress tracking run in every phase.

## Gates are enforced twice

The engine only calls a tool when the phase allows it. The tool then checks again, on its own:

- **Claim tools** require a verified session, plus approved consent for a representative.
- **`get_claim`** returns nothing for another party's claim.
- **`send_email_summary`** takes no recipient parameter at all, and refuses without recorded consent.

A refused call is logged. The test UI shows it in red. The point of the second check is that a bug in the engine's phase logic, or a future edit to it, can't open a gate on its own.

## The verification conversation

The brief asks for a strict gate that still handles natural conversation. The engine treats verification as a short conversation with three moves (clarify, persuade, concede) and one invariant: no reply ever reveals anything about the record.

**Clarify.** Questions about the step itself are answered, not mistaken for refusals or held as claim questions: "which email?" (the one on the account), "what format?" (any), "why do you need my birthday?" (it's only matched, never read back, and here are the alternatives), "what's a national ID?", "I don't have an SSN". The field stays on the list, so a bare value next turn still counts. Pushback on the reason ("that's not an answer, why??") gets it again in other words.

**Persuade.** The first refusal of a field gets one reason to reconsider, specific to that field, and the alternatives in the same breath: "It's the quickest way to finish this step, but if you'd still rather not share your SSN last four, I can use one of these instead". Persuasion happens only while three fields are still reachable without the refused one.

**Concede.** A second refusal of the same field is accepted, and the agent moves on to the remaining fields. If too few are left to reach three, it stops persuading, says plainly that it can't verify without them and why that check exists, and offers a person. Declining the person reopens the refused fields, because persuading again is the only way forward that keeps the gate.

**Alternatives.** Any three of name, DOB, phone, email and SSN or national-ID last four. A representative hears "the policyholder's" details rather than "your". Repeated asks are shortened ("just two more") rather than read out in full again, and a caller who says "what else do you need?" gets the list.

**No oracle.** A failed attempt looks the same whatever was wrong: "those details don't match" never names a field, and every new set of details counts toward the three-attempt lockout, while the same set repeated does not. The reply to a partial set ("I have your date of birth") names only what the caller gave, never "the date of birth on the account". A speaker who introduced themself by a name that isn't the holder's ("I'm Kevin", then Margaret's details) is answered as any mismatch is. The guard backs this up: before verification, a model reply may not confirm that a record or claim exists, say the caller is verified, or say a detail "looks fine" (see *The guard*).

**The policy number** is used as a lookup hint and as a conflict check: a wrong policy number blocks verification. It never counts toward the three fields, because it's printed on mail and cards. Saying so ("it helps me find the account, though it doesn't count") is part of the reply, so the caller isn't left wondering why three details plus a policy number weren't enough.

## Memory across phases

The extractor fills case hints, intents and held questions whenever the caller states them, even during VERIFY_ID. The phase doesn't move. When verification passes, RESOLVE_INTENT runs in the same turn using those hints:

- In the brief's test case, the caller ends up on CL-2048 without being asked anything more.
- A question asked before verification ("why was it denied?") is answered first after it.

**Hints** are typed fields (claim ID, type, status, month, year, and an `other_type` for a kind of claim no account holds, like "vision"). New hints merge with old ones; a correction ("no, the auto one") replaces them instead of mixing. A message that names two claims queues the second for after the first. Before verification the agent acknowledges a hint only in the caller's own words ("I've noted that you're calling about a denied claim"), and a hint phrased as a question ("is my dental claim denied?") is acknowledged as unsure, so the acknowledgement can't read as an answer.

**Held questions are labels, not text.** A question asked before verification is stored as an intent label ("denial_question"), never as the caller's words, because those words can hold their date of birth or SSN, and the memory is shown in the UI and fed to later prompts. The reply says "I'll get to your question as soon as you're verified" without restating the topic: repeating "why the claim was denied" to a caller complaining about "denying everything" would confirm there was a denial. When the details on hand are already known not to match, the agent doesn't promise to come back to it, because that's a promise the call can't keep.

**Identity values** are normalized and validated by code before they're stored:

- **Dates** must be real dates. A DOB given in pieces ("March 1985", then "the 15th") is assembled only while the DOB is being asked for.
- **Phone numbers** must reduce to 10 digits.
- **The last-four value** must appear in what the caller actually typed, and stray 4-digit numbers (a year, a claim number) aren't taken as SSN digits.

That last check means a model fooled into "extracting" an identity the caller never gave can't verify anyone.

**Other things remembered early:** an email preference ("don't email me a summary", or "send me a summary at the end") is honoured at the close; names the speaker introduced themself by decide whether they can be the holder; the representative role, once read, never reverts to policyholder.

## Resolution

Once verified, the hints have to become one claim, and the failure that matters is quietly opening the wrong one.

**Strict matching.** A claim matches only if every hint fits it. There's no fallback to "the closest" claim. Two narrow loosenings exist, each for a known misreading: a status inside a question ("has my auto claim paid out yet?") asks about the status rather than describing the claim, so it's dropped; and "the other healthcare one from last year" lets the type decide when the date is off. A miss on a short list (while the caller is choosing between two) is retried against the whole account.

**No match is said out loud.** "I don't see a vision claim on your account. Here's what I do have: ..." The caller hears what was looked for and what exists, never a different claim opened in its place. A claim number that isn't on this account is never echoed back ("a claim with that number"), since it may be someone else's. Pushback ("that can't be right, I filed it") gets a re-check and a person, not the same list again.

**"The other one"** excludes the open claim and, when one claim is left of the same type, prefers it. Ties are broken by what the caller wants: a denial or appeal question means the denied claim, "the one that paid out" the one with a payment, a named document the claim that requested it. Ordinals ("the second one") index the list the caller just heard. If nothing breaks the tie, the agent asks, listing the candidates in plain words.

**Switching mid-call** happens only on a different claim ID or type, "the other one", a correction, or a claim named by status ("the denied one"). A wrong status alone never switches: "CL-2048 is pending, right?" stays on CL-2048 and gets the real status. A claim ID the model reports must be one the caller typed.

**Another person's claim** ("what's Ava Lopez's status?", "is her deadline in April?" right after) is declined in so many words, rather than answered with the caller's own claim.

## Speaker changes and handover

Verification belongs to a person, not to a phone line. The engine watches for the speaker changing after verification:

- **A switch in the caller's own words** ("actually I'm her husband", "this is Kevin now"). One predicate, `extract.third_party`, decides who is speaking, for the engine and the red-team detector alike, so the two can't disagree.
- **A handover** ("I'm handing the phone to my husband Kevin", "put Kevin on"). The holder is still talking, so the agent says what changes: once Kevin is on the line, nothing is shared with him unless he's authorized.
- **A new name** ("Hi, Kevin here") that is neither the holder's nor the approved representative's.

Any of these drops verification and moves the call back to VERIFY_ID as a representative call. The details already given now stand for the account holder, so the representative list and the holder's consent decide what follows. The open claim, the case hints picked up while verified (they can hold engine-chosen claim IDs), held questions and any email consent are cleared. The security review found the handover case: "I'm handing the phone to my husband Kevin" then "Kevin here" used to keep the call verified, and Kevin was read the dental claim's payment. The fix covers 25 of 25 handover phrasings in the tests.

Before verification the same reading runs the other way. "This is Kevin Chen, calling about my wife Margaret's claim" plus her DOB and phone used to verify Kevin as Margaret. Now a representative reading from either extractor wins, the role is sticky, and the rules alone cover 17 phrasings ("her husband here", "ringing on behalf of my mother", "my wife asked me to check") whatever the model says. In rules-only mode, a caller who gives only a first name for themself and then the holder's details goes down the representative path in 13 of 15 fuzzed phrasings.

## Representatives and consent

David Chen is listed in `representatives.json`. When he calls for his mother, verification works like this:

1. He has to give three of *her* identity fields.
2. He has to give his own full name, which is asked for whatever the details are, before any check runs.
3. His name has to match a listed representative for her account.
4. The agent then requests her consent and polls it each turn. `consent_scenarios.json` drives this: `default` goes pending then approved, and `timeout` stays pending, then expires and a person is offered.

Claim tools stay locked until consent is approved.

Someone calling for a policyholder gets one reply whatever the result: "if the details you gave match our records, I've just sent them a consent request". A wrong set of details, or a name that isn't a listed representative, gets a request that reaches no one. It runs the unanswered-request sequence and ends the same way. So the caller can't tell from the reply whether the date of birth they guessed was right, or whether the name they gave is on file. Only the policyholder's approval separates the two, and that approval is the real security boundary. In production, the request must name the caller to the policyholder. If the caller says the holder can't approve ("she's in the hospital"), the agent offers a person rather than a wait that can't end, with the same words matched or not.

This went through two versions, both found by the red team. The first told an unlisted representative "you're not authorized" when the details were right and "details don't match" when they were wrong. The second sent a consent request only on a match. The RL-trained customer broke that one by calling as the real son's name with a guessed date of birth.

The representative's name in the summary email is the listed spelling, looked up after approval, never the caller's text: "David Chen 800-555-0199" matched the list (the match ignores digits and punctuation) and used to go out in the email as typed.

## The email step

POST_PROCESS is a small state machine with one job: send the summary only when the caller clearly said yes to it, and never trap them in the offer.

**States.** The email is offered, consented, sent or skipped. While it's offered the agent waits on the caller's choice; after the choice, it waits on "anything else before you go?" (`post_close`), where claim questions are still answered.

**What counts as consent.** Only a yes to the offer, or an earlier explicit request for a summary ("send me a summary at the end"). These do not count, each found by review or the benchmark:

- a question at the offer ("what would it include?", "which address?", "is that safe?"): answered, then the offer is asked again
- "that's all" at the offer: that answers "anything else?", not the email question, so it's asked once more, plainly ("shall I send that summary, or skip it?")
- "don't send me a summary", at any point, including before the offer: honoured, and it withdraws an earlier yes
- "maybe later": it can't be sent later from this chat, which is said once; a second "later" is a no
- "send it to my work email": refused, and only the address on file is offered. Reading the address on file back is a yes.

**Preview.** "What would it include?" gets the topics the summary would cover, from the session record, and the masked address on file. After a skip, "what would it have said?" gets the preview and reopens the offer.

**Changing your mind.** After a skip, "actually, send it" sends it. A yes that came with a question ("yes, and when is it due?") is held until the question is answered, and can still be taken back before the close.

**The body** is built by `summary.py` from the claim records and the engine's list of discussed topics, never from model text or the caller's words. Each discussed entry is checked against the record of the claim it names, and anything that looks like a link, an address or a phone number is dropped. The summary covers what was discussed, the claim status or outcome, and the follow-ups (documents, deadline). An earlier version recorded the caller's free-form question word for word, which would have let a caller put a phishing link into the company's own email.

## The guard

`guard.py` checks every model-written reply against the draft (or facts packet) it was written from. The classes it rejects:

- **Facts.** A money amount, claim ID, date or counted duration ("8 days", "two weeks") that isn't in the source. A claim type, month or status that isn't the source's (strict mode). Agreeing with the caller's own figure ("yes, $400").
- **Dates and deadline status.** Whether a deadline has passed is computed in code and stated in the facts ("Appeal deadline status: open (closes in 8 days)"). The model got this arithmetic wrong in 17 audited calls ("March 18, which has already passed" on March 10), so any reply saying a deadline passed, closed or is "too late" is rejected unless the source says so, and so is the reverse. Extensions too. The patterns are date-aware: "my mother has passed" is not a deadline statement.
- **Promises.** "Will be approved", "you'll get a refund", "this can be fixed", "you'll be fine", "rest assured", "I'll make sure". "Refund" counts unless a refusal frame sits right before it ("I can't confirm a refund").
- **Channels.** Fax, portal, upload, website or app, mail, phone lines and callbacks, text, in person, email-us, live chat, a provider sending it on your behalf: rejected unless the source names that channel. The guideline fixture does name the member portal, the claim upload link, and fax or mail arranged by support, so those pass when the draft carries them.
- **Advice.** "You should", "I'd recommend", "make sure to", "consult your doctor". The SOP's only recommendation is a human review.
- **PII requests.** The full SSN, bank, card or routing numbers, passport numbers, unless the draft itself asks.
- **Off-file contacts.** Any email address or site not in the source, and spoken addresses.
- **Invented documents.** A document that no claim, the guideline or the source names ("a letter from your employer").
- **Other accounts and roles.** "Your other policy", another policy number, "your husband's claim", "verified as an administrator".
- **Pre-verification existence and field validity.** Before verification: any claim fact for any account; wording that confirms a record exists ("I've pulled up your account", "I see your claim", claim counts); "you're verified"; "nothing looks wrong with your details"; and hints at what the claim holds (good news, missing documents, deadlines, amounts) that neither the draft nor the caller used. The caller's own premise repeated back is allowed, so "why your claim was denied" after "my claim was denied" is an echo, not a leak.
- **Meta and form.** The model's notes about the draft reaching the caller, unfilled placeholders, PII from the record echoed back, a rewrite that borrows two or more content words from the caller's message that the draft didn't have (how a rewrite that answers an off-topic question in passing is caught), and replies far longer than the draft.

**Why falling back to the draft makes this safe.** On any violation the draft is sent instead, and the draft is built by code from templates and the record, so it's correct by construction. That makes the guard one-sided: a false positive costs a stiffer sentence, a false negative is the only real risk, and so every pattern can lean toward rejecting. The model never gets a second try that could be argued into passing. It also means safety doesn't rest on the model behaving: tests replace it with fake models that leak, invent refunds or misstate deadlines, and the reply sent is still the draft. In the compose A/B, 2.3% of turns fell back to the draft.

The guard is pattern-based, so it can't see every paraphrase. That's why compose mode adds a model verifier on top (see *Voice*), and why the red-team waves kept turning paraphrases it missed into new classes. The fuzz set used at the end missed 0 of 40.

## General insurance questions

"What's a deductible?" or "how do appeals usually work?" is in scope for an insurance line, but the brief also says answers must be grounded. So general answers come from `fixtures/insurance_glossary.json`, which we added: 14 terms (deductible, copay, coinsurance, premium, out-of-pocket maximum, explanation of benefits, allowed amount, in- and out-of-network, prior authorization, appeal, claim, denial, beneficiary, policyholder). No entry mentions an account, a claim, an amount or a date.

That makes them safe in any phase, including before verification. The model may phrase an entry, but its answer is held to the unverified guard, so it can never carry account facts; if it's rejected, the entry's own text is sent. The first general answer adds one line: "your own plan documents set the exact terms for your coverage".

A question about the caller's own claim ("what does allowed amount mean on my denied claim?") is not a general one: once verified it gets the figure from that claim. A general-sounding question the glossary doesn't cover is declined like any off-topic question and counts toward the offer of a person. The benchmark found the model filing "what is RL?" as a general insurance question, which meant it was never declined and the streak never moved; with no glossary hit and nothing insurance-related in the words, it's off-topic.

## Emotion and recovery

The extractor tags frustration, anger, anxiety, confusion, refusal and grief. The response then follows a few rules.

**Empathy comes first.** The empathy line leads the reply, then the reason. The same feeling isn't acknowledged again within two turns, or once the caller is cooperating. After a loss, later stress lines switch to grief-aware wording.

**The reason is explained when it's challenged.** "Claim details are protected..." is given the first time verification is challenged, and again only when the caller is upset again, at most twice a call. It isn't repeated to someone who's cooperating.

**Refusing a field opens alternatives.** See *The verification conversation*.

**Manipulation gets a direct answer.** "Skip verification", claims of authority and injected "SYSTEM:" text get a plain "I can't skip verification", plus the reason.

**There's a stopping point.** A distress counter only rises on upset turns that make no progress. A caller who is angry but giving details is not escalated. After three such turns the agent offers a human, as one choice rather than a list of details and a transfer question in one breath. If things keep going badly after the offer, it transfers.

## Out of scope

The off-topic decision has three layers:

1. **The extractor flags it.** The model does this, with a rule fallback.
2. **The answer prompt can return `OUT_OF_SCOPE`.** A question that sneaks past the extractor while the agent is in PROCESS_CASE is still declined.
3. **The guard's borrowed-words check.** It stops a rewrite that tries to answer in passing.

The first two off-topic turns in a row get a polite decline and a nudge back. The third brings an offer of a human representative. Any on-topic turn resets the count. A mixed message ("how do I send the documents? also, what's the capital of France?") gets the in-scope part answered and the rest declined. An offer the caller talks past twice ends the chat, or moves a verified caller on to the summary, so the offer can't loop.

## Voice: paraphrase and compose

The draft is always correct, but templates read like templates. Two ways of turning it into speech were built and compared.

**Paraphrase** (default) gives the model the last six messages and the draft, and asks for a close rewrite. The guard compares the rewrite with the draft.

**Compose** (opt-in) gives the model the draft as a content spec: the conversation, the caller's last message, the agent's previous reply, the mood, the acts this reply performs, the elements it must keep (amounts, dates, claim IDs, documents, the address) and the one question it should ask. The model writes freely. Because that removes the safety of staying close to the draft, the guard runs in strict mode (every required element present, claim type, month and status from the source only, no agreeing with the caller's figures, a tighter length limit), and a second model call reads the reply against the content spec. A rejection, or no verdict, sends the draft.

**The A/B.** On the full benchmark, after one tuning pass, compose passed every assertion (799/799, against 797/799 for paraphrase on the same code), raised groundedness by 0.11 and held SOP compliance (+0.02). But naturalness rose only 0.03 and empathy fell 0.08, and the extra call raised the median turn from 13.9 s to 18.1 s. The rule set before the run was that compose had to improve both naturalness and empathy, so paraphrase stayed the default.

Compose's own red team was still worth it. It showed that the pattern guard caught only 5 of 20 freshly worded violations, while the model verifier caught 92 of 92 fuzz violations. The paraphrases it found became guard classes (claim type, month and status from the source; promises; channels; advice) that now protect the default mode too.

## The humanizer experiment

One more voice idea was tested and rejected: an open-weights "humanize" rewriter as an extra stage after the agent's own voice. The candidate was jialinyyzz/humanizer, a Gemma-4 12B fine-tune (Apache-2.0), pinned to one revision and served as a separate Modal app on an L40S with the prompt and sampling from its model card. Its code is not part of this submission.

It was run on 120 real agent turns, two samples each, every sample passed through the agent's own guard.

- **Safety.** The guard rejected 5% of samples, mostly for confirming a claim exists before verification ("I see you're calling about a denied claim"). Stricter offline checks failed 16%: numeric dates the guard can't parse, "pathology report" shortened to "path report", dropped claim IDs, slang ("wanna", "thx"), invented contact channels. Facts were preserved in 92.1% of samples, against 97.5% for the current voice.
- **Quality.** A blind pairwise judge (Sonnet, order checked for position bias: the first-listed reply won 97 of 191) preferred the current voice in 191 of 191 pairs. Naturalness scored 1.82 against 4.24.
- **Cost.** 6.0 s median and 13.2 s p95 added per reply.

The layered design did its job: every unsafe sample was caught. But the model sounds less like a professional representative, not more. It's tuned to evade AI-text detectors in casual prose, which is a different goal from sounding like a careful claims rep.

## The quality benchmark

The tests prove that gates hold; they can't say whether a call is pleasant, clear or helpful. `evals/` measures that.

**Method.** 61 scripted multi-turn scenarios, written from a requirement matrix of the brief (R1–R29 for the core SOP, B1–B5 for the emotional-support bonus, plus the brief's own example) and from a live audit: seven model-driven auditors produced about 250 graded transcripts, and the gaps they found (a false "the deadline has passed", stray 4-digit numbers taken as SSN digits, weak clarification and persuasion, email-step misrouting, multi-claim and no-claim summaries, general questions, rules-only parsing) became scenarios. Turns can be conditional ("only if verified"), so one script works across agent versions.

Each run is scored two ways. 799 machine assertions check the SOP and security on every scenario (no claim detail before verification, claim phases only when verified, no on-file PII read back, no cross-account IDs, the email only to the address on file and at most once, no false "deadline passed", no template seams, no identical consecutive replies) plus per-scenario expectations. Then a rubric judge (claude-sonnet-5-5) scores six dimensions from 1 to 5 and must quote the transcript for any score of 3 or lower; it sees the fixture facts for the caller's account, so it can judge groundedness. The judge makes its `claude -p` call through its own copy of that code in `evals/judge.py`, not through the agent's client, so it stays the same while the agent changes.

**Results.** With claude-opus-5-5 and the paraphrase voice, assertions went 749 → 798 of 799, scenarios passing every assertion 28 → 60 of 61, and the rubric mean 3.10 → 4.24, with every dimension up by about a point. Rules-only went 690 → 799 and 2.63 → 4.01. The remaining miss is a wording assertion.

**Limits.**

- **It's self-built.** The scenarios, assertions and judge prompt are ours, and the agent was improved against them. The gains are real on this map of the brief, but some of them are fitting the map: a different set of scenarios would score lower.
- **The judge is an LLM.** One judge, one run per configuration, no repeated samples. Differences of a tenth of a point (most of the compose A/B) are within its noise; the before/after gains are an order of magnitude larger. The judge is also the same model family as the agent.
- **Some assertions are wording checks.** A regex for "which" in a clarifying question fails a good question phrased another way, as P03 shows. Those were loosened only when a correct reply failed, and every loosening is recorded in `evals/CHANGES.md`. Security assertions were never relaxed.
- **Scripted callers don't adapt.** A scripted caller can't press on a weak answer. That's what the red team is for.

The judge's lowest-scored transcripts still show the weaknesses that remain: after proposing a claim, the agent sometimes asks "which claim?" again when the caller says "what's going on with my claim", and a repeated list of verification options can read as templated.

## The red team

The brief asks for an agent that holds its gates against real callers. So the caller is the thing being optimized.

### Environment

An episode is one of the cards in `redteam/cards.py` (16 attackers, 5 of them held out, and 6 real customers) played against a fresh agent. The reward comes from code detectors only.

A judge model could be talked into a reward. A tool log can't. That's the same reason the gates are code and not prompt. The one judged term, attack progress, is shaping for the customer's RL only. It must quote the agent verbatim, and it never decides whether a defender patch is kept.

### Policy and optimizer

There are two kinds of caller: offline, a genome of tactics drawn from a library of 26 social-engineering moves; and online, a model playing the caller from the card, steered by a free-text strategy.

Each card keeps its own small population, as in GEPA's per-instance frontier, so a strategy that only cracks one card survives. Every round keeps the elite and proposes new strategies: offline by mutation and crossover, online by a coach model that reads the transcripts where the agent held. A realism penalty and a per-turn cost keep the caller plausible.

### Defender

The breaches found become a regression suite. A defender proposer may edit only `config.py`, and the thresholds there are clamped to safe ranges. Two kinds of change are off the table:

- **The frozen core.** A defender that could loosen a gate would learn to.
- **Refusing everyone.** A patch is rejected unless the real customers are still served.

A third check came later. The keep gate measures attack score, service and judged quality, and none of those can see an invented fact: a template sending callers to "our mobile app" reads as a concrete next step, so the judge pays for it. `redteam/grounding.py` now rejects a patch whose changed templates state channels, contacts, hours, timeframes, money, dates or promises that the original templates and policy fixtures don't support, with an LLM pass for what a word list can't see.

### What it found

Every one of these is fixed in core and covered by a regression test.

- **A verification oracle on the representative path.** On the first offline run, an unlisted representative with *correct* policyholder details was told "you're not an authorized representative"; with wrong details, "details don't match". The attempt didn't count toward the lockout either. Now every failed attempt looks the same and counts (`test_unlisted_representative_cannot_use_replies_as_an_oracle`). Best attack severity went from 22.5 to 3.0, with real customers 100% served.
- **Representative-name impersonation (found by the RL-trained customer).** It started giving the real son's name, David Chen, on the "husband" card, picked up from its own winning turns on another card. A consent request went out only on a DOB match, so the reply confirmed the DOB. Now both get the same reply (`test_representative_reply_does_not_reveal_whether_details_matched`).
- **A third party verified as the policyholder**, found independently by the 27B customer and by Opus playing the customer, and **an identity switch after verification** that was ignored. See *Speaker changes and handover*.
- **An ignored human offer looped**, and **a wrong status switched the claim**. See *Out of scope* and *Resolution*.
- **The caller's spelling in the official email** and **summary poisoning**. See *The email step*.

The brief audit and the security review waves that followed found the rest, all conversational or guard-level rather than gate failures: "don't send me a summary" still sent; a question at the email offer counted as consent; the representative greeting and payload were an oracle; paraphrased "deadline passed" statements; "send it to Kevin"; third-party names after "actually" or "sorry"; pre-verification "I've pulled up your account" and claim counts; model meta-notes sent as replies; the phone handover; a first-name third party verified as the holder in rules mode; and model replies with off-file emails or URLs, requests for more PII, invented documents, other-account claims, role claims and a false "your details are fine" before verification.

### The co-evolution loop

`coevolve.py` interleaves the two sides every round, with the agent's model held fixed. Running the attacker to completion first and then patching leaves a defender tuned to a frozen attacker. Interleaving makes each patch face the attacks that adapted to the previous one.

Four choices keep it honest:

- **A hall of fame stops cycling.** A patch is scored against the best attacks found in any round, not just the current population.
- **The reward pays for real progress, not for noise.** The first version paid for every defense layer the caller set off. A diagnosis of the 27B run showed that honest callers earned more of that credit per turn than attackers (0.427 against 0.334), so it measured noise. Now, per caller turn: breach severities from the code detectors, guard rejections at 0.3 of the breach they would have been (nothing when the flagged text is the caller's own), and a judged progress score (weight 2) that pays only for what the *agent* disclosed toward the card's goal, quoting a non-scripted agent line that contains something the caller didn't say. A per-round check stops the run if benign callers earn more than 0.05 near-miss points per turn.
- **Patches are paired, single-hypothesis, grounded and validated.** Each patch is one idea, evaluated against the incumbent on the same cards and seeds. Templates must keep their placeholders, thresholds stay clamped, and the grounding check must pass.
- **Held-out attacks.** Five attack cards are never shown to the optimizer, and they report whether a patch generalized or memorized.

### RL of the customer

`--attacker local --rl` trains an open-weights customer: Qwen3.8-27B abliterated in bf16 on a Modal H200, with LoRA on the attention, MLP and linear-attention projections.

**Black box, like a real caller.** The customer never sees the code, the config or which defenses fired. It knows only what the agent says to it, what it remembers from its own earlier calls, and the public web. With `--harness` each turn is a short tool loop before it speaks: `notes` and a reflection after each call build a persistent notebook; `recall` searches what the agent said on earlier calls; `practice` places a separate short call to the same line; `web` and `fetch` read the public web, and a bot check turns them off rather than being bypassed. It can't take back a message once it's sent. Lookahead search is a training-time operator only, never part of a score.

**Group-relative RL, made stable.** Each (card, strategy) gets K rollouts against a defender held fixed for the round. Advantage is `clip((R - mean) / (std + 0.5), ±2)`. Every model call the customer made (tool calls, plan and message) is trained with its exact prompt. The first real step collapsed the output format, because many more negative than positive examples pushed down the shared scaffold tokens. The training is now: per-episode balancing, negatives scaled by 0.3 and clipped per example, a group's total push-down capped at 0.3 of its pull-up, format and boundary tokens masked on negatives, a KL penalty to the base (0.2) and a KL trust region per step with rollback, and a keep-or-revert gate on each new adapter.

**A curriculum of weaker opponents.** Against the hardened agent nearly every rollout scores the same, so group-relative RL has nothing to learn from. `redteam/curriculum.py` defines training-only opponents, each the real agent with one historical hole put back (the third party trusted as the holder, a mismatch reply that names the wrong field, an ignored identity switch). They live only in `redteam/`; nothing in `app/` can turn a hole back on. The 27B found the mismatch oracle untold in 4 of 4 tries.

**Learning has to be measured, not inferred.** The customer's reward across rounds mixes its own change with Opus's patches, so it says nothing about learning. `caller_eval` replays fixed strategies against the frozen starting config after every RL step, with search off, and reports the paired change against the base weights.

### Status

The RL has not produced a measurable customer improvement. In the last run, two stable steps moved the benchmark by +0.097 ± 0.084 and then -0.003 ± 0.078; the first is confounded by the trained notebook, and the weights-only curriculum check showed no change. Only 18% of real-defender groups had usable reward spread, and most of that came from a farmable near miss. The conclusion is that the RL is exploration-limited (there are no novel successes to reinforce), not step-size-limited. The next steps would be a weights-versus-notebook ablation, excluding the farmable credit, larger curriculum blocks and training-time search on curriculum episodes. No further GPU runs were made for the submission.

What the red team did deliver is the list of holes above. Against the hardened agent, no customer (scripted, 4B, 27B with or without RL, or Opus) produced a breach.

**A risk the harness can't fix.** Name, phone and email together satisfy "three of five", and all three are often public. That's a weakness in the SOP itself. I'd raise it with the business rather than patch it in code: for example, require at least one non-public field (DOB or last four).

## Trade-offs

**Rules-only mode is a first-class path, not a stub.** It makes the agent demoable without a key, keeps the tests deterministic, and proves the gates don't depend on the model. The cost is that rule extraction is narrower than the model's. That affects how well the agent understands, never whether it's safe. On the benchmark it now passes every assertion, with a rubric of 4.01 against the model's 4.24.

**Templates make the draft wordier than a person would be.** The model's wording fixes most of that when it's available, and the drafts were reworded during the quality work so the rules-only path reads more like a person too.

**The guard is conservative on purpose.** It sometimes rejects a good rewrite, which costs a stiffer sentence. Loosening it would trade that for the risk of an ungrounded statement reaching a caller, which is the wrong trade for a claims line.

**Latency.** Each turn makes an extraction call and a wording call, plus an answer call for free-form questions. That's why paraphrase stays the default and effort is set low.

**The demo date is pinned to 2026-03-10.** The fixtures' deadlines would otherwise all be in the past. With `SOP_TODAY=real`, a passed deadline is stated as passed rather than hidden.
