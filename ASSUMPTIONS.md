# ASSUMPTIONS.md

Every assumption Project A makes, with the statutory provision it rests on.

**Status of this document: Hand-worked (AI-generated). NOT independently verified.**
Nothing here has been checked against the Income Tax Department's calculator or by a
human reviewer. Section 11 lists the points I want reviewed before they are relied on.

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
following *Gestetner Duplicators*. If the official calculator you check in A.9 includes
commission, my 30-case comparison will diverge on any case with commission — so **no
test case includes commission**, and the config records the salary base explicitly.
**Decision needed:** keep the statutory reading, or match the calculator?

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
