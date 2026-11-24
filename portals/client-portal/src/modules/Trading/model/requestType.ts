// «Тип запроса» — внутренняя пометка предложения. В текст, который рассылается клиентам, она не попадает.
export const requestTypes = ['receive_payment', 'send_payment'] as const
export type RequestType = (typeof requestTypes)[number]
export const defaultRequestType: RequestType = 'receive_payment'
export const requestTypeLabels: Record<RequestType, string> = {
  receive_payment: 'Получить оплату',
  send_payment: 'Отправить оплату',
}
// Карточки без значения (старые данные, старый сервер) считаются «Получить оплату».
export const requestTypeOf = (value: unknown): RequestType =>
  value === 'send_payment' ? 'send_payment' : defaultRequestType
