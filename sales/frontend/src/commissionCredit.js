export function commissionCreditPolicy(branch, month) {
  if (month !== '1405/08') return null
  const name = String(branch || '').replaceAll('ي', 'ی').replace(/\s+/g, ' ').trim()
  if (name === 'هیبرید خراسان') return { kind: 1, previousRate: 0.5, currentRate: 1 }
  if (name === 'هیبرید اصفهان') return { kind: 2, previousRate: 0.2, currentRate: 0.4 }
  return null
}

export function sumMonthlyMaps(rows, key) {
  const result = {}
  for (const row of rows) {
    for (const [month, amount] of Object.entries(row[key] || {})) result[month] = (result[month] || 0) + amount
  }
  return result
}

export function approvalDebtMonths(finance) {
  if (!finance || !Array.isArray(finance.debtors)) return null
  const result = sumMonthlyMaps(finance.debtors, 'by_month')
  const expected = finance.debtors.reduce((sum, debtor) => sum + (debtor.amount_rial || 0), 0)
  const assigned = Object.values(result).reduce((sum, amount) => sum + amount, 0)
  const ledgerDebt = finance.open_account_receivable_rial
  if (typeof ledgerDebt === 'number' && Math.abs(ledgerDebt - expected) > 1) return null
  return Math.abs(expected - assigned) <= 1 ? result : null
}

export function monthlyCreditApproval(row, month) {
  const policy = commissionCreditPolicy(row.branch, month)
  if (!policy) return null
  const debt = row.debt_by_month
  const gross = row.gross_by_month
  if (!debt || !gross) return { ok: null, policy }
  const september = debt['1405/06'] || 0
  const october = debt['1405/07'] || 0
  const november = debt['1405/08'] || 0
  const octoberGross = Math.max(0, gross['1405/07'] || 0)
  const novemberGross = Math.max(0, gross['1405/08'] || 0)
  return {
    policy,
    ok: september <= 0 && october <= policy.previousRate * octoberGross && november <= policy.currentRate * novemberGross,
    fields: { approval_sep: september, approval_oct: october, approval_nov: november,
      approval_oct_gross: octoberGross, approval_nov_gross: novemberGross,
      approval_oct_rate: policy.previousRate, approval_nov_rate: policy.currentRate },
  }
}
