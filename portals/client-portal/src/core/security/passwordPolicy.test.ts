import { passwordSchema } from './passwordPolicy'

describe('password policy projection', () => {
  test.each(['StrongPass1', 'Long password With Digits 2026'])('accepts %s', (value) => {
    expect(passwordSchema.safeParse(value).success).toBe(true)
  })

  test.each([
    'Short1',
    'alllowercase1',
    'ALLUPPERCASE1',
    'NoDigitsHere',
    `StrongPass1\n`,
    `StrongPass1\0`,
    `A1${'a'.repeat(255)}`,
  ])('rejects a value outside the backend policy', (value) => {
    expect(passwordSchema.safeParse(value).success).toBe(false)
  })
})
