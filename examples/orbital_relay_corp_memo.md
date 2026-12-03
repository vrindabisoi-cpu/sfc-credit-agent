# Credit memo: Orbital Relay Corp (fictional)

Documents reviewed: [10k_excerpt.txt], [diligence_report.txt], [term_sheet.txt]

## 1. Recommendation

**Approve.** Grade A, risk score 5.3 [calculated], where a higher score means higher risk.
Category scores [calculated]: financial 2.8, contracts 9.5, collateral 12.0, technical 0.0, legal 0.0.
No override rules changed the decision.

## 2. Repayment capacity

- Cash on hand: $80.0M [10k_excerpt.txt].
- Cash burn: none, as operating cash flow is positive [10k_excerpt.txt].
- Runway: 99+ months [calculated].
- DSCR: 2.00x [calculated], from cash flow available for debt service of $30.0M [term_sheet.txt] against annual debt service of $15.0M [term_sheet.txt].
- Debt due within 24 months: $10.0M [10k_excerpt.txt], which is 0.12x cash on hand [calculated].

## 3. Contracts and customers

- Revenue: $120.0M [10k_excerpt.txt].
- Backlog: $300.0M [10k_excerpt.txt], covering the loan 5.17x [calculated].
- Largest customer's share of revenue: 25.0% [10k_excerpt.txt].
- Revenue dependent on milestones: 5.0% [10k_excerpt.txt].

## 4. Collateral and recovery

- Collateral value: $100.0M [diligence_report.txt]; loan-to-value 58.0% [calculated].
- Useful life 15 years [diligence_report.txt] against a tenor of 7 years [term_sheet.txt], leaving a buffer of 8 years [calculated].
- Asset held in an SPV: yes [term_sheet.txt]. Lender step-in rights: yes [term_sheet.txt].
- Collateral location: on-orbit [term_sheet.txt].
- Why this matters: with an SPV and step-in rights, the lender can take over the asset company and keep the satellite earning instead of selling it at a distressed price. For collateral in orbit this is the only practical way to recover it.

## 5. Space-specific risks

- Launch status: operational [10k_excerpt.txt].
- Launch provider: SpaceX Falcon 9 [diligence_report.txt].
- Launch services agreement: not applicable, as the asset is already operational.
- License: granted [diligence_report.txt].
- Uptime: 99.5% [diligence_report.txt].
- Insurance: 100.0% of asset value [diligence_report.txt].

## 6. Stress results

- Base: score 5.3, Approve, DSCR 2.00x, runway 99+ months [calculated].
- Downside: score 18.3, Approve with conditions (override: DSCR below 1), DSCR 0.59x, runway 99+ months [calculated].
- Severe: score 23.0, Refer / decline (override: Negative DSCR (cash flow below zero) and runway under 24 months), DSCR -2.03x, runway 21.1 months [calculated].

## 7. Pricing and conditions

- All-in rate: 6.28% [calculated], which is the base rate of 4.30% plus a spread of 197.7 bp [calculated].
- Annual interest: $3.64M [calculated].
- Maximum loan: $82.3M at an advance rate of 82.3% [calculated], against $58.0M requested [term_sheet.txt].

Conditions:
1) Maintain in-orbit and third-party liability insurance for the life of the loan.
2) Quarterly financial and asset-performance reporting to the lender.

## 8. Missing data

No credit variables are missing.

---

Audit trail: run ID [fd698f638968], config version [b2ba7f428372].

Prototype output for testing the pipeline; not a lending decision.
