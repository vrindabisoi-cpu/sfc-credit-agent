# Credit memo: Groundlink Stations (fictional)

Documents reviewed: [10k_excerpt.txt], [diligence_report.txt], [term_sheet.txt]

## 1. Recommendation

**Approve with conditions.** Grade B, risk score 32.6 [calculated], where a higher score means higher risk.
Category scores [calculated]: financial 48.6, contracts 33.1, collateral 15.2, technical 22.8, legal 25.0.
- Override: Debt due in 24 months exceeds cash: cannot be a plain Approve.

## 2. Repayment capacity

- Cash on hand: $30.0M [10k_excerpt.txt].
- Cash burn: none, as operating cash flow is positive [10k_excerpt.txt].
- Runway: 99+ months [calculated].
- DSCR: 1.45x [calculated], from cash flow available for debt service of $29.0M [term_sheet.txt] against annual debt service of $20.0M [term_sheet.txt].
- Debt due within 24 months: $45.0M [10k_excerpt.txt], which is 1.50x cash on hand [calculated].

## 3. Contracts and customers

- Revenue: $70.0M [10k_excerpt.txt].
- Backlog: $90.0M [10k_excerpt.txt], covering the loan 2.25x [calculated].
- Largest customer's share of revenue: 40.0% [10k_excerpt.txt].
- Revenue dependent on milestones: 15.0% [10k_excerpt.txt].

## 4. Collateral and recovery

- Collateral value: $55.0M [diligence_report.txt]; loan-to-value 72.7% [calculated].
- Useful life 20 years [diligence_report.txt] against a tenor of 6 years [term_sheet.txt], leaving a buffer of 14 years [calculated].
- Asset held in an SPV: yes [term_sheet.txt]. Lender step-in rights: no [term_sheet.txt].
- Collateral location: ground [term_sheet.txt].
- Why this matters: ground collateral can be repossessed and sold directly; an SPV and step-in rights also let the lender take over the asset company and keep it earning instead of selling at a distressed price.

## 5. Valuation

- Operating value: $44.7M [calculated], the present value of $9.0M a year of net asset cash flow ($14.0M [term_sheet.txt] revenue less $5.0M [term_sheet.txt] operating costs) over 8 years, the shorter of the useful life [diligence_report.txt] and the contract term [term_sheet.txt], at a 12% discount rate [diligence_report.txt].
- With contract renewal to the full useful life of 20 years: $67.2M [calculated].
- Recovery value after a default: $22.8M [calculated], from selling the equipment alone (equipment-only value $30.0M [diligence_report.txt]), because the lender does not have both an SPV and step-in rights; after recovery costs of 15% [term_sheet.txt] and a 12-month transfer delay [term_sheet.txt].
- Appraised value: $55.0M [diligence_report.txt], which is 141.6% [calculated] above our recovery value (more than 25% above: treat the appraisal with caution).
- Loan-to-value on recovery value: 175.7% [calculated]. Loss given default: 43.1% [calculated].

## 6. Space-specific risks

- Launch status: proven [10k_excerpt.txt].
- Launch provider: not applicable, as the collateral is on the ground.
- Launch services agreement: not applicable, as the collateral is on the ground.
- License: granted [diligence_report.txt].
- Uptime: 98.0% [diligence_report.txt].
- Insurance: 80.0% of asset value [diligence_report.txt].

## 7. Stress results

- Base: score 32.6, Approve with conditions (override: Debt due in 24 months exceeds cash), DSCR 1.45x, runway 99+ months [calculated].
- Downside: score 40.6, Approve with conditions, DSCR 0.62x, runway 47.7 months [calculated].
- Severe: score 51.3, Refer / decline (override: Negative DSCR (cash flow below zero) and runway under 24 months), DSCR -0.73x, runway 10.4 months [calculated].

## 8. Pricing and conditions

- All-in rate: 8.73% [calculated], which is the base rate of 4.30% plus a spread of 443.4 bp [calculated].
- Annual interest: $3.49M [calculated].
- Maximum loan: $37.8M at an advance rate of 68.7% [calculated], against $40.0M requested [term_sheet.txt].

Conditions:
1) Reduce the loan to $37.8M [calculated] or add collateral to support the $40.0M request [term_sheet.txt]. This also keeps loss given default within 40% (now 43.1% [calculated]).
2) Provide a refinancing plan for the $45.0M of debt due within 24 months [10k_excerpt.txt] before drawdown.
3) Require step-in rights for the lender in the security documents.

## 9. Missing data

No credit variables are missing.

---

Audit trail: run ID [07c2e7509ae3], config version [2fa4a3e79114].

Prototype output for testing the pipeline; not a lending decision.
