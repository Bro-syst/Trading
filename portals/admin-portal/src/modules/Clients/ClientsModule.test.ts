import { describe, expect, it } from 'vitest'
import { StaffPage } from '@/modules/Clients'

describe('Staff module boundary', () => {
  it('exports the staff page', () => {
    expect(StaffPage).toBeTypeOf('function')
  })
})
