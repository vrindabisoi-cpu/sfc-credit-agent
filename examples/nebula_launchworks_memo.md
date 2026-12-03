# Credit memo: Nebula Launchworks (fictional)

Documents reviewed: [10k_excerpt.txt], [diligence_report.txt], [term_sheet.txt]

## 1. Recommendation

**Refer / decline.** Grade E, risk score 82.7 [calculated], where a higher score means higher risk.
Category scores [calculated]: financial 83.3, contracts 93.6, collateral 81.7, technical 70.0, legal 80.0.
No override rules changed the decision.

## 2. Repayment capacity

- Cash on hand: $20.0M [10k_excerpt.txt].
- Annual cash burn: $60.0M [10k_excerpt.txt].
- Runway: 4.0 months [calculated].
- DSCR: 0.40x [calculated], from cash flow available for debt service of $4.0M [term_sheet.txt] against annual debt service of $10.0M [term_sheet.txt].
- Debt due within 24 months: $15.0M [10k_excerpt.txt], which is 0.75x cash on hand [calculated].

## 3. Contracts and customers

- Revenue: $5.0M [10k_excerpt.txt].
- Backlog: $10.0M [10k_excerpt.txt], covering the loan 0.20x [calculated].
- Largest customer's share of revenue: 80.0% [10k_excerpt.txt].
- Revenue dependent on milestones: 70.0% [10k_excerpt.txt].

## 4. Collateral and recovery

- Collateral value: $40.0M [diligence_report.txt]; loan-to-value 125.0% [calculated].
- Useful life 5 years [diligence_report.txt] against a tenor of 5 years [term_sheet.txt], leaving a buffer of 0 years [calculated].
- Asset held in an SPV: no [term_sheet.txt]. Lender step-in rights: no [term_sheet.txt].
- Collateral location: on-orbit [term_sheet.txt].
- Why this matters: with an SPV and step-in rights, the lender can take over the asset company and keep the satellite earning instead of selling it at a distressed price. For collateral in orbit this is the only practical way to recover it.

## 5. Valuation

- Operating value: $20.0M [calculated], the present value of $7.0M a year of net asset cash flow ($12.0M [term_sheet.txt] revenue less $5.0M [term_sheet.txt] operating costs) over 4 years, the shorter of the useful life [diligence_report.txt] and the contract term [term_sheet.txt], at a 15% discount rate [diligence_report.txt].
- With contract renewal to the full useful life of 5 years: $23.5M [calculated].
- Recovery value after a default: $0.0M [calculated]: the asset is in orbit without an SPV or step-in rights, so the lender cannot take it over or repossess the hardware.
- Appraised value: $40.0M [diligence_report.txt]; with no recovery value, the appraisal cannot be relied on after a default.
- Loan-to-value on recovery value: not available (no recovery value, so the loan is fully exposed). Loss given default: 100.0% [calculated].

## 6. Space-specific risks

- Launch status: emerging [10k_excerpt.txt].
- Launch provider: Corvid Launch Aster-1 [diligence_report.txt].
- Launch services agreement: not signed [10k_excerpt.txt].
- License: pending [diligence_report.txt].
- Uptime: not available [missing].
- Insurance: 30.0% of asset value [diligence_report.txt].

## 7. Stress results

- Base: score 82.7, Refer / decline, DSCR 0.40x, runway 4.0 months [calculated].
- Downside: score 82.7, Refer / decline, DSCR -0.27x, runway 3.6 months [calculated].
- Severe: score 82.7, Refer / decline, DSCR -0.90x, runway 3.3 months [calculated].

## 8. Pricing and conditions

- All-in rate: 13.24% [calculated], which is the base rate of 4.30% plus a spread of 894.3 bp [calculated].
- Annual interest: $6.62M [calculated].
- Maximum loan: $17.5M at an advance rate of 43.6% [calculated], against $50.0M requested [term_sheet.txt].

Conditions:
1) Reduce the loan to $17.5M [calculated] or add collateral to support the $50.0M request [term_sheet.txt].
2) Sponsor equity injection so that cash flow covers debt payments (DSCR now 0.40x [calculated]).
3) Fund a debt service reserve account at closing; runway is only 4.0 months [calculated].
4) Add recoverable security before funding: on current terms the lender would recover nothing after a default (loss given default 100% [calculated]).

## 9. Missing data

- Uptime: request the technical diligence report.

---

Audit trail: run ID [9c818aa94053], config version [2fa4a3e79114].

Prototype output for testing the pipeline; not a lending decision.
