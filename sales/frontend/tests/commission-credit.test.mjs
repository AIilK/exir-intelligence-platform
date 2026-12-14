import test from 'node:test'
import assert from 'node:assert/strict'
import { commissionCreditPolicy, monthlyCreditApproval, approvalDebtMonths, sumMonthlyMaps } from '../src/commissionCredit.js'

const row = (branch, debt = {}, gross = {}) => ({ branch, debt_by_month: { '1405/06': 0, '1405/07': 0, '1405/08': 0, ...debt }, gross_by_month: { '1405/07': 1000, '1405/08': 2000, ...gross } })
test('Khorasan inclusive ceilings and each failing month', () => {
  const valid = row('هیبرید خراسان', { '1405/07': 500, '1405/08': 2000 })
  assert.equal(monthlyCreditApproval(valid, '1405/08').ok, true)
  for (const [month, amount] of [['1405/06', 1], ['1405/07', 501], ['1405/08', 2001]]) {
    assert.equal(monthlyCreditApproval({ ...valid, debt_by_month: { ...valid.debt_by_month, [month]: amount } }, '1405/08').ok, false)
  }
})
test('Isfahan uses the gross sales of each month', () => {
  const valid = row('هیبرید اصفهان', { '1405/07': 200, '1405/08': 800 })
  assert.equal(monthlyCreditApproval(valid, '1405/08').ok, true)
  for (const [month, amount] of [['1405/06', 1], ['1405/07', 201], ['1405/08', 801]]) {
    assert.equal(monthlyCreditApproval({ ...valid, debt_by_month: { ...valid.debt_by_month, [month]: amount } }, '1405/08').ok, false)
  }
})
test('scope is Aban 1405 and the two exact branches', () => {
  assert.equal(commissionCreditPolicy('هیبرید خراسان جنوبی', '1405/08'), null)
  assert.equal(commissionCreditPolicy('هیبرید اصفهان', '1405/07'), null)
  assert.equal(commissionCreditPolicy('هیبرید اصفهان', '1405/09'), null)
})
test('missing monthly finance cannot approve; zero sales has zero allowance', () => {
  assert.equal(monthlyCreditApproval({ branch: 'هیبرید اصفهان' }, '1405/08').ok, null)
  assert.equal(monthlyCreditApproval(row('هیبرید خراسان', { '1405/07': 1 }, { '1405/07': 0 }), '1405/08').ok, false)
  assert.equal(monthlyCreditApproval(row('هیبرید خراسان', {}, { '1405/07': 0, '1405/08': 0 }), '1405/08').ok, true)
  assert.equal(approvalDebtMonths({ debtors: [{ amount_rial: 100, by_month: {} }] }), null)
})
test('customer and supervisor monthly totals reconcile', () => {
  const finance = { debtors: [{ amount_rial: 100, by_month: { '1405/07': 100 } }, { amount_rial: 200, by_month: { '1405/08': 200 } }] }
  assert.deepEqual(approvalDebtMonths(finance), { '1405/07': 100, '1405/08': 200 })
  assert.deepEqual(sumMonthlyMaps([{ debt: approvalDebtMonths(finance) }, { debt: { '1405/07': 40 } }], 'debt'), { '1405/07': 140, '1405/08': 200 })
})
