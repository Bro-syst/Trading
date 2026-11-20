import { z } from 'zod'
import { passwordSchema } from '@/core/security/passwordPolicy'

export const clientEmailSchema = z.string().email()
export const clientPasswordSchema = passwordSchema

export const addClientUserSchema = z.object({
  email: clientEmailSchema,
  password: clientPasswordSchema,
  confirmPassword: z.string(),
}).refine((value) => value.password === value.confirmPassword, { path: ['confirmPassword'] })

export const replaceClientPasswordSchema = z.object({
  password: clientPasswordSchema,
  confirmPassword: z.string(),
}).refine((value) => value.password === value.confirmPassword, { path: ['confirmPassword'] })
