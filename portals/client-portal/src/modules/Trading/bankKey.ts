export function bankKeyStatus(bik: unknown, account: unknown): 'unchecked' | 'unsupported' | 'valid' | 'invalid' {
  const b = typeof bik === 'string' ? bik.trim() : ''
  const a = typeof account === 'string' ? account.trim() : ''
  if (!/^\d{9}$/.test(b) || !/^\d{20}$/.test(a)) return 'unchecked'
  if (!/^(405|406|407|408)/.test(a)) return 'unsupported'
  return Array.from(b.slice(-3) + a).reduce((sum, digit, index) => sum + Number(digit) * [7, 1, 3][index % 3], 0) %
    10 ===
    0
    ? 'valid'
    : 'invalid'
}
export const bankKeyLabels = {
  valid: 'сошёлся',
  invalid: 'не сошёлся',
  unchecked: 'не проверен',
  unsupported: 'не проверяется этим алгоритмом',
} as const
