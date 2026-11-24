import { z } from 'zod'

export const cardSchema = z
  .object({
    term_id: z.number(),
    company: z.string(),
    inn: z.string().nullable(),
    source_chat: z.string(),
    date: z.string(),
    offer_type: z.string(),
    request_type: z.string().optional(),
    terms: z.record(z.unknown()),
    client_fields: z.record(z.unknown()),
    unknown: z.array(z.string()),
    match: z.string(),
  })
  .passthrough()
