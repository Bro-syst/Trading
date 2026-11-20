import { z } from 'zod'

export const passwordSchema = z
  .string()
  .min(8)
  .max(256)
  .regex(/[A-Z]/)
  .regex(/[a-z]/)
  .regex(/[0-9]/)
  .refine((value) => !/[\0\r\n]/.test(value))
