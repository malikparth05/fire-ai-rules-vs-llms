# ASSUMPTIONS.md

Every assumption Project A makes, with the statutory provision it rests on.

**Status of this document: Hand-worked (AI-generated). Partly verified against a
third party.** The statutory readings below drive the engine, and the engine has since
been checked against the Income Tax Department's own calculator: 30 cases, 60 regime
figures, **57 exact** (RESULTS_A.md §5, 2026-11-29). That covers the slab tables, the
s.87A cliff and its marginal relief, all four surcharge bands, surcharge marginal
relief, cess and the deduction caps — so those readings are no longer only
self-consistent. The three divergences are one cause: the calculator does not apply
s.288B, where the statute is on this repo's side.

**What that check did not reach**, and so remains unverified: **Rule 2A (section 7)**,
because the calculator's Advance tab takes salary after exempt allowances and has no
HRA field, so on the four HRA cases the figure entered already contained this repo's
own Rule 2A arithmetic; the **commission** question in 11.2, which no worksheet case
exercises; and everything in section 11 that is a judgement rather than a computation.
Section 11 lists the points I want reviewed before they are relied on.

Sources are the extracts in `project_a/sources/extracts/`, whose provenance and
SHA-256 hashes are in `project_a/sources/METADATA.json`. Clause IDs (e.g. `ITA-87A`)
are defined in `clause_registry` at the foot of each `project_a/config/fy_*.yaml`.

---

## 1. Scope

Salary income only, for a **resident individual**. Capital gains, business or
professional income, income from other sources, let-out house property and
agricultural income are all out of scope, per the assignment PDF (p2, "Scope").

This matters more than it looks:

- The surcharge bands in `FA2025-SCH1-PI-A-surcharge` distinguish total income
  *including* and *excluding* dividend and ss.111A/112/112A income. With no such
  income in scope, only the simple "including" limbs can ever apply, so the old
  regime reaches 37% and the new regime is capped at 25%.
- Residency is assumed, not inferred. The 60-79 and 80+ slabs in
  `FA2025-SCH1-PI-A` items (II) and (III) are expressly confined to an individual
  "being a resident in India". A non-resident of any age gets item (I).
  **The engine does not model residency**; it assumes resident. Flagged in 11.1.

## 2. Age bands (`ITA-87A`, `FA2025-SCH1-PI-A`)

| Band | Condition | Old-regime basic exemption |
|---|---|---|
| `below_60` | under 60 throughout the previous year | Rs 2,50,000 |
| `senior` | 60 or more but under 80 **at any time** during the previous year | Rs 3,00,000 |
| `super_senior` | 80 or more **at any time** during the previous year | Rs 5,00,000 |

"At any time during the previous year" is the Schedule's own wording, so someone
turning 60 on 31 March 2025 is a senior citizen for FY 2024-25.

The **new regime has one table for all ages** (`ITA-115BAC(1A)(ii)`): s.115BAC(1A)
states a single Table with no age variants, and the age provisos in Finance Act 2025
s.2(2) attach only to Paragraph A of the First Schedule. So an 85-year-old in the new
regime gets a Rs 3,00,000 exemption, not Rs 5,00,000.

For 80D the relevant age test is different again: s.80D Explanation (i) defines
"senior citizen" as **60 or more**, resident in India. There is no 80+ tier in 80D.

## 3. Which reliefs each regime allows

Authority for the new-regime denials is `ITA-115BAC(2)(i)` and
`ITA-115BAC(2)(ii)(b)`, read verbatim from `ita_s115bac.txt`.

| Relief | Old | New | Authority |
|---|---|---|---|
| Standard deduction s.16(ia) | Rs 50,000 | **Rs 75,000** | `ITA-16(ia)`, `ITA-16(ia)-proviso` |
| HRA exemption s.10(13A) | yes | no | s.115BAC(2)(i) excludes "clause (13A) ... of section 10" |
| s.80C | yes | no | s.115BAC(2)(i) excludes Chapter VI-A except 80CCD(2), 80CCH(2), 80JJAA |
| s.80CCD(1B) | yes | no | same |
| s.80D | yes | no | same |
| Self-occupied home-loan interest s.24(b) | yes | no | s.115BAC(2)(i) excludes "clause (b) of section 24 in respect of the property referred to in sub-section (2) of section 23" |
| Set-off of house-property loss against salary | yes, capped | no | old: `ITA-71(3A)`; new: s.115BAC(2)(ii)(b) |
| s.87A rebate | yes | yes, different limits | `ITA-87A` and its first proviso |

Note the asymmetry that trips people up: the standard deduction is **larger** in the
new regime (Rs 75,000 vs Rs 50,000), because the Finance (No. 2) Act 2024 s.10 proviso
substitutes "seventy-five thousand rupees" only "where income-tax is computed under
clause (ii) of sub-section (1A) of section 115BAC". Also, s.16(ia) caps the deduction
at "the amount of the salary" — so a person with Rs 40,000 of salary gets Rs 40,000,
not Rs 75,000.

## 4. Old-regime slabs: the marginal-rate derivation

`FA2025-SCH1-PI-A` states the old regime cumulatively ("Rs. 12,500 plus 20 per cent of
the amount by which the total income exceeds Rs. 5,00,000"). The config stores
marginal rates instead. **This is a derivation, so here is the check** - the
Schedule's own cumulative constants must fall out of the marginal rates:

| Band | Schedule's constant | From marginal rates | Match |
|---|---|---|---|
| below_60, over Rs 5,00,000 | Rs 12,500 | (5,00,000 - 2,50,000) x 5% = 12,500 | yes |
| below_60, over Rs 10,00,000 | Rs 1,12,500 | 12,500 + 5,00,000 x 20% = 1,12,500 | yes |
| senior, over Rs 5,00,000 | Rs 10,000 | (5,00,000 - 3,00,000) x 5% = 10,000 | yes |
| senior, over Rs 10,00,000 | Rs 1,10,000 | 10,000 + 5,00,000 x 20% = 1,10,000 | yes |
| super_senior, over Rs 10,00,000 | Rs 1,00,000 | 5,00,000 x 20% = 1,00,000 | yes |

All five reproduce exactly, so the marginal representation is faithful and no
information is lost. Note there is **no 10% or 15% band in the old regime**: it goes
5% -> 20%, which is a frequent source of hand-calculation errors.

## 5. Order of computation

```
gross salary
  - HRA exemption                      (old only)   ITR-2A
  = salary after exemptions
  - standard deduction s.16(ia)                     ITA-16(ia)
  = income from salary
  - self-occupied interest, capped     (old only)   ITA-24(b)-proviso2, ITA-71(3A)
  - Chapter VI-A: 80C, 80CCD(1B), 80D  (old only)   ITA-80CCE etc.
  = total income            -> round to nearest Rs 10            ITA-288A
  x slab rates                                      FA2025-SCH1-PI-A / ITA-115BAC(1A)(ii)
  = income-tax
  - s.87A rebate                                    ITA-87A
  + surcharge on the post-rebate tax                FA2025-SCH1-PI-A-surcharge
  - surcharge marginal relief                       FA2025-SCH1-PI-A-marginal-relief
  + 4% Health and Education Cess                    FA2025-s2(11)
  = tax payable             -> round to nearest Rs 10            ITA-288B
```

Three ordering choices are worth stating explicitly, because each changes the answer:

1. **Rebate before surcharge and before cess.** s.87A gives a deduction "from the
   amount of income-tax"; Finance Act 2025 s.2(1) then increases "the income-tax
   computed" by surcharge, and s.2(11) applies cess to "income-tax ... as increased by
   the applicable surcharge". So rebate -> surcharge -> cess.
2. **Rounding happens twice and only twice** - s.288A on total income, s.288B on the
   final amount payable. Intermediate figures (HRA exemption, slab tax, surcharge,
   cess) are **not** rounded. The engine carries them exactly.
3. **Surcharge thresholds are tested on total income, not on tax.** The Schedule says
   "having a total income ... exceeding fifty lakh rupees".

## 6. Rounding (`ITA-288A`, `ITA-288B`)

Both sections say: ignore paise, then round to the nearest multiple of ten, with
"five or more" rounding **up**. So this is half-up to the nearest Rs 10, not
banker's rounding. s.288A applies to total income; s.288B to the amount payable.

## 7. HRA exemption (`ITR-2A`, `ITA-10(13A)`)

Exempt amount = **least of**:

| Limb | Rule 2A | Config key |
|---|---|---|
| (a) | actual HRA received for the relevant period | - |
| (b) | rent actually paid **minus one-tenth of salary** | `rent_minus_salary_fraction: 0.10` |
| (c)(i) | **one-half** of salary, metro | `metro_fraction: 0.50` |
| (c)(ii) | **two-fifth** of salary, non-metro | `non_metro_fraction: 0.40` |

Assumptions inside this:

- **"Salary" = basic + dearness allowance only, and DA only where the terms of
  employment so provide.** Rule 2A Explanation (i) imports the definition in Fourth
  Schedule Part A rule 2(h): *"'salary' includes dearness allowance, if the terms of
  employment so provide, but excludes all other allowances and perquisites."*
  Commission on a fixed percentage of turnover is commonly included in practice, but
  **that comes from case law, not from the statute or the Rules**, and the assignment
  restricts me to official sources. I therefore exclude commission. Flagged in 11.2.
- **Metro means the four cities the Rule actually names**: Bombay, Calcutta, Delhi and
  Madras. The config also accepts Mumbai / Kolkata / Chennai as the same places under
  their current names. Rule 2A has never been amended to add Bangalore, Hyderabad,
  Pune or Gurgaon, so those are non-metro at two-fifths.
- **Relevant period is assumed to be the whole previous year** unless a case says
  otherwise. Rule 2A Explanation (ii) defines it as the period the accommodation was
  occupied; part-year cases must state the months.
- **If rent paid is nil or does not exceed one-tenth of salary, limb (b) is zero or
  negative, so the exemption is nil.** A negative limb is floored at zero, not allowed
  to reduce the other limbs.
- **One-tenth of salary is truncated to whole rupees** - `engine.py` computes limb (b)
  as `rent_paid - int(0.10 * salary)`. No source I have prescribes this; s.288A rounds
  *total income* and s.288B the *amount payable*, and neither speaks to an intermediate
  limb, so this is an implementation choice and not a reading of the statute. It differs
  from exact arithmetic by at most Re 1 in the exemption, which moves the final tax by
  Rs 10 in roughly 0.2% of old-regime cases through s.288B. `tests/oracle.py` uses the
  same truncation, so the suite cannot see it: agreement there is agreement between two
  copies of one decision. **Decision needed:** keep the truncation, or carry the limb
  exactly and round only where the statute says to?

## 8. Deduction caps

| Relief | Cap | Authority |
|---|---|---|
| s.80C | Rs 1,50,000 | `ITA-80C(1)` |
| s.80C + 80CCC + 80CCD(1) **together** | Rs 1,50,000 | `ITA-80CCE` |
| s.80CCD(1B) | Rs 50,000, **outside** the 80CCE ceiling | `ITA-80CCD(1B)` |
| s.80D self/family insurance | Rs 25,000, or Rs 50,000 if the insured person is a senior citizen | `ITA-80D(2)(a)`, `ITA-80D(4)` |
| s.80D parents' insurance | Rs 25,000, or Rs 50,000 if a parent is a senior citizen | `ITA-80D(2)(b)`, `ITA-80D(4)` |
| s.80D medical expenditure, self/family | Rs 50,000, **senior citizen with no health insurance only** | `ITA-80D(2)(c)` + first proviso |
| s.80D medical expenditure, parents | Rs 50,000, same condition | `ITA-80D(2)(d)` + first proviso |
| s.80D self/family overall | Rs 50,000 for (a)+(c) combined | `ITA-80D(2)-proviso2` |
| s.80D parents overall | Rs 50,000 for (b)+(d) combined | `ITA-80D(2)-proviso2` |
| s.80D preventive health check-up | Rs 5,000, **within** the above, not on top | `ITA-80D(2A)` |

So the maximum s.80D for FY 2024-25 is **Rs 1,00,000** (self senior Rs 50,000 +
parents senior Rs 50,000), or Rs 75,000 for a non-senior taxpayer with senior parents.
s.80CCD(1B) sits outside s.80CCE, so Rs 1,50,000 + Rs 50,000 = Rs 2,00,000 is
available where both are fully funded.

## 9. Self-occupied home-loan interest (`ITA-24(b)`, `ITA-71(3A)`)

Two caps apply in sequence, and they are not the same provision:

1. **s.24(b)**: for a property under s.23(2) (self-occupied), the first proviso caps
   interest at **Rs 30,000**; the second proviso raises it to **Rs 2,00,000** where the
   capital was borrowed **on or after 1 April 1999** and acquisition or construction
   completed **within five years** from the end of the FY in which it was borrowed. The
   last proviso caps the aggregate of both provisos at Rs 2,00,000.
2. **s.71(3A)**: the resulting house-property loss can be set off against salary only
   up to **Rs 2,00,000**.

Assumption: unless a test case says otherwise, the loan is treated as **qualifying**
(post-1999 and completed within five years), so the Rs 2,00,000 cap applies. Cases that
test the Rs 30,000 limb say so explicitly. Because both caps are Rs 2,00,000, s.71(3A)
only bites when there is other house-property income or interest on a second property,
which is out of scope — it is modelled anyway so the clause trail is complete.

## 10. Rebate and surcharge

### 10.1 s.87A rebate

| Regime | Total income limit | Maximum rebate | Marginal relief |
|---|---|---|---|
| Old | Rs 5,00,000 | Rs 12,500 | **No** |
| New | Rs 7,00,000 | Rs 25,000 | **Yes** |

The main limb of s.87A (old regime) is a cliff: at Rs 5,00,000 total income the rebate
wipes out the tax; at Rs 5,00,010 it vanishes entirely and roughly Rs 13,000 of tax
appears. **The statute provides no marginal relief for this limb**, so the engine must
reproduce the cliff rather than smooth it. This is deliberate and is tested at
Rs 5,00,000 and Rs 5,00,010 (s.288A rounds total income to multiples of ten, so
"+Rs 1" cases become +Rs 10 after rounding — see 11.5).

The new-regime limb does have relief. s.87A first proviso clause (b): where total
income exceeds Rs 7,00,000 and the tax payable exceeds the excess over Rs 7,00,000, the
rebate equals **tax payable minus (total income - Rs 7,00,000)**. Effect: the extra tax
can never exceed the extra income.

### 10.2 Surcharge

| Total income over | Old regime | New regime |
|---|---|---|
| Rs 50,00,000 | 10% | 10% |
| Rs 1,00,00,000 | 15% | 15% |
| Rs 2,00,00,000 | 25% | **25% (cap)** |
| Rs 5,00,00,000 | 37% | **25% — no 37% band** |

The new-regime cap comes from the Finance Act 2025 s.2(3) proviso, whose clause (iii)
stops at "exceeding two crore rupees, at the rate of twenty-five per cent". There is no
37% limb for s.115BAC(1A) income, so the new regime has **three** marginal-relief
thresholds (50L, 1cr, 2cr) and the old regime has **four** (50L, 1cr, 2cr, 5cr).

### 10.3 Marginal relief on surcharge

The provisos are phrased as a ceiling, not a formula. For a threshold T:

> the total amount payable as income-tax and surcharge shall not exceed the total
> amount payable as income-tax **and surcharge** on a total income of T by more than
> the amount of income that exceeds T

So: `relief = max(0, (tax+surcharge at I) - (tax+surcharge at T) - (I - T))`.

One subtlety taken straight from the text: at the **Rs 50,00,000** threshold the
proviso says "shall not exceed the total amount payable as income-tax on a total income
of fifty lakh rupees" — **income-tax only, no surcharge**, because no surcharge is
payable at exactly Rs 50,00,000. At the 1cr, 2cr and 5cr thresholds the wording is
"income-tax **and surcharge**". The engine uses the comparison figure the statute
actually names at each threshold rather than one general formula. Cess is applied
**after** marginal relief and is not part of the comparison.

---

## 11. Ambiguities I am flagging rather than deciding silently

### 11.1 Residency is assumed, never checked
The senior and super-senior slabs require residence in India; s.80D's "senior citizen"
definition does too. The input schema has no residency field, so every case is computed
as a resident. **Decision needed:** add a `resident: bool` input, or state the
restriction in the README and leave it out? My recommendation is to state it and leave
it out, since the PDF scopes this to "a salaried person in India".

### 11.2 "Salary" for HRA excludes commission
Per Fourth Schedule Part A rule 2(h) I exclude commission from the HRA salary base.
Most published calculators include commission at a fixed percentage of turnover,
following *Gestetner Duplicators*. This was flagged before the official-calculator
check as the divergence most likely to bite; it never did, because **no test case
includes commission** and the config records the salary base explicitly. So the
30-case comparison in RESULTS_A.md §5 says nothing either way about this reading, and
it stays untested rather than confirmed. **Decision needed:** keep the statutory
reading, or match the calculator?

### 11.3 A retrospective amendment I cannot read
The consolidated Act's footnote 4 against s.87A's first proviso clause (b) reads:
*"Sub. for 'seven' by Act No. 7 of 2025, w.e.f. 1-4-2026 [As amended by Act No. 4 of
2026, w.r.e.f. 1-4-2025]"*. **Act No. 4 of 2026 is not one of my permitted sources**,
and "w.r.e.f. 1-4-2025" means retrospective effect from AY 2025-26 — the very year
Project A computes. I have assumed the FY 2024-25 figures are Rs 7,00,000 / Rs 25,000,
which is what reversing the Finance Act 2025 substitution gives. **This is the single
biggest correctness risk in Project A.** Decision needed: should I obtain Act No. 4 of
2026 (Finance Act 2026) and check what it did to s.87A for AY 2025-26?

### 11.4 Tie-break for the recommended regime
Where both regimes produce identical tax to the rupee, I recommend the **new regime**,
on the grounds that it requires no proof of investment or rent. That is a product
judgement, not a statutory one, and it is recorded as such in the output. **Decision
needed:** confirm, or prefer the old regime, or return "either"?

### 11.5 "Threshold +/- Rs 1" cases collide with s.288A
The working prompt asks for cases at every threshold "+/- Rs 1". But s.288A rounds total
income to the nearest Rs 10, so a total income of Rs 7,00,001 *is* Rs 7,00,000 and the
+Rs 1 case is not actually above the threshold. I therefore build each boundary at
**three** points: exactly T, T - Rs 10 and T + Rs 10, and additionally at T + Rs 1 and
T - Rs 1 **before** rounding, to prove the rounding itself behaves. This is a
deliberate departure from a literal reading of the instruction, and it is the more
meaningful test.

### 11.6 Surcharge marginal relief at Rs 50,00,000 in the new regime
The Finance Act 2025 s.2(3) marginal-relief proviso for s.115BAC(1A) cases uses the
same "income-tax on a total income of fifty lakh rupees" wording as the old regime. I
read it the same way (no surcharge in the comparison figure). Worth a second pair of
eyes, since it moves the answer by a few thousand rupees in the 50L-51L band.

### 11.7 Gross salary vs CTC vs in-hand
The plain-language parser must never treat these as interchangeable. "CTC" typically
includes employer PF and gratuity, which are not salary income; "in-hand" is net of tax
and PF. The parser therefore asks a clarifying question whenever a description gives
only CTC or only in-hand pay, rather than converting with an assumed ratio. No
conversion factor appears anywhere in the config, by design.

---

# Project B — NYC 311 data-quality layer

Project A's assumptions are about statute. These are about *measurement*: each one is a
choice that could make a reported detection rate better or worse than the truth, so each
is written down with the direction of the bias it introduces.

## 12. The extract

### 12.1 Calendar 2023 is the dataset's own wall clock
Socrata serves `created_date` as a floating timestamp with no zone. "Created in calendar
year 2023" is therefore interpreted in the dataset's own local time, which is what the
`$where` filter compares against. No timezone conversion is applied anywhere; applying
one would move rows across the year boundary for no stated benefit.

### 12.2 Every column is read as text, deliberately
Three of the twelve problem types are about *representation*: a date format switching, a
numeric column arriving as strings, coordinates swapped. A loader that parsed those
columns would repair the defects on the way in, and the raw-data profile would describe
pandas' parsing rather than the data. So the raw extract is all text, and the clean
baseline is the first place real types appear.

### 12.3 22 of 34 columns
The kept columns are the ones the 12 problem types touch. Cross streets, intersections,
`bbl`, park fields, council and police districts, and the GeoJSON `location` blob are
dropped as redundant or unused. This is what keeps 3.2 M rows inside 8 GB of RAM, and it
means no detector in this project can use a signal those columns would have carried.

### 12.4 Date windows, not offset paging
Measured 2026-11-28: a 50,000-row page at `$offset=0` over the whole-year filter took
22.7 s, and a 100,000-row page with `$order` over the same filter did not return within
135 s, while the same request narrowed to one week returned 53,060 rows in 34.1 s. The
year is therefore fetched as ~53 weekly windows. A window that returns as many rows as
its `$limit` is treated as an error rather than accepted, because a truncated window
would look identical to a complete one in every downstream count.

## 13. The clean baseline

### 13.1 "Clean" means free of the 12 problems, not "typical"
Ground truth requires that the batch the injector starts from does not already contain
the problem being injected. The raw 2023 data does contain several of them. So clean is
defined by exclusion, with every check named and the rows failing each check reported.

**Direction of the bias:** the clean baseline is *easier* than production data. A
false-alarm rate measured only on it would be optimistic. RESULTS_B.md therefore reports
false-alarm rates on the raw data as well, where a "false alarm" may in fact be a true
find — the two numbers answer different questions and are never averaged.

### 13.2 Rows carrying an ambiguous ZIP are excluded, not repaired
A ZIP is accepted as belonging to a borough when at least 98% of its rows agree and it
has at least 50 rows. ZIPs below that are left ambiguous and every row carrying one is
excluded. ZIP 10463 genuinely straddles the Bronx and Manhattan, so "repairing" those
rows would mean inventing a fact the data does not contain.

### 13.3 The ZIP-to-borough reference is derived from the data itself
The assignment restricts sources to the ones it names, so no external ZIP table is used.
This makes the raw-data ZIP/borough finding **circular**: it reports rows that disagree
with their own ZIP's modal borough, which is a disagreement count and not an error
count. It is still the right baseline, because it is exactly what a detector with no
external table can know. Stated in the finding itself, not only here.

### 13.4 Whitespace is normalised, not excluded
Leading, trailing and doubled whitespace in the categorical columns is repaired and the
number of affected rows is recorded. It is a real defect but a harmless one to fix, and
leaving it in would add noise to every category-based detector for no measurement value.

### 13.5 A 40/60 reference/benchmark split
Reference tables are learned from 40% of the clean rows and every measurement is taken on
the other 60%. The split is `blake2b(unique_key) % 100 < 40`, not Python's `hash()`,
which is salted per process and would put the same row in different splits on different
runs.

**Why it matters:** a complaint/descriptor pair that is valid but rare may be missing
from the allowed-pair table simply because it never appeared in the reference split. When
a detector flags it, that is a *genuine* false alarm and it is counted as one. A table
built from all the data would have hidden that cost.

## 14. The injector

### 14.1 Rates are exact counts, not coin flips
`rate=0.02` on 10,000 rows corrupts exactly 200 rows, sampled without replacement.
Binomial sampling would add variance to every reported detection rate for no benefit and
would make small batches unusable.

### 14.2 One generator per (seed, problem type, batch)
Each corruption's generator is derived from `blake2b(seed | slug | batch_id)` rather than
drawn from one shared stream, so the rows chosen for type (f) do not depend on whether
type (d) was applied first. With a shared stream, every measurement would silently depend
on the order the types happened to be applied in.

### 14.3 Four of the twelve problems are not row-level
Renamed/dropped column and type change are `column` scope; a date-format switch is
`segment` scope (the switch point, not a row set); a null spike is `group` scope (an
agency). Scoring those four as row-level recall would produce a number with no meaning.
They are measured as "was this batch flagged", with the false-alarm rate measured on
uncorrupted batches.

### 14.4 The injector and the rules detector share a reference table
"A descriptor that does not belong to this complaint type" and "a ZIP from another
borough" are only definable against some notion of what is legitimate, and both the
injector and the rules detector read that table. For types (i) and (j) the rules
detection rate is therefore partly tautological and must not be read as evidence that
rules beat an LLM there.

**What is informative instead:** the false-alarm rate on uncorrupted benchmark batches,
where the table's gaps cost real precision, and how the statistical and LLM families do
without the table. RESULTS_B.md reports those.

### 14.5 Type (l) injects reserved values only
Synthetic personal data uses the 555-0100–555-0199 phone range reserved for fiction, the
RFC 2606 domains (`example.com`, `example.org`, `example.net`) and invented names.
Nothing the injector writes can reach a real person, and a test enforces it. The same
discipline applies in reverse to the profiler: every personal-data example is redacted
before it is written to a results file, because reporting the problem must not duplicate
it.

### 14.6 Type (k) is lopsided, and the labels say so
The clean baseline is overwhelmingly `Closed` rows — an open request with a filled-in
resolution text is itself close to a defect, so the clean definition excludes most of
them. The main direction injected is therefore "open status with a closure text". The
reverse direction is injected only when the reference tables hold enough open-status
templates, and each label records which direction was used so the two can be scored
apart rather than averaged into one misleading figure.

### 14.7 Personal-data patterns are tight, and the recall cost is reported
A loose phone pattern matches NYC house numbers, precinct numbers and the 10-digit
`unique_key` itself. The patterns therefore require separators or a country code, and a
bare 10-digit run is not treated as a phone number. Where that costs recall, the
benchmark reports the recall rather than loosening the rule.
