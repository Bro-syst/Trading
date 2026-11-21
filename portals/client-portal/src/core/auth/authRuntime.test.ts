import { emitUnauthorized, notifySignedOut, subscribeSignedOut, subscribeUnauthorized } from './authRuntime'

const who = { accountId: 'a1', userId: 'u1' }

describe('signed-out registry', () => {
  test('hands the identity of the user who signed out to every subscriber until it unsubscribes', () => {
    const first = vi.fn()
    const second = vi.fn()
    const stopFirst = subscribeSignedOut(first)
    const stopSecond = subscribeSignedOut(second)
    notifySignedOut(who)
    expect(first).toHaveBeenCalledWith(who)
    expect(second).toHaveBeenCalledWith(who)
    stopFirst()
    notifySignedOut(who)
    expect(first).toHaveBeenCalledTimes(1)
    expect(second).toHaveBeenCalledTimes(2)
    stopSecond()
  })

  test('a failing subscriber neither stops the others nor the caller', () => {
    const after = vi.fn()
    const stopBad = subscribeSignedOut(() => {
      throw new Error('storage unavailable')
    })
    const stopAfter = subscribeSignedOut(after)
    expect(() => notifySignedOut(who)).not.toThrow()
    expect(after).toHaveBeenCalledWith(who)
    stopBad()
    stopAfter()
  })

  test('is separate from the unauthorized registry', () => {
    const signedOut = vi.fn()
    const unauthorized = vi.fn()
    const stopSignedOut = subscribeSignedOut(signedOut)
    const stopUnauthorized = subscribeUnauthorized(unauthorized)
    emitUnauthorized()
    expect(unauthorized).toHaveBeenCalledTimes(1)
    expect(signedOut).not.toHaveBeenCalled()
    stopSignedOut()
    stopUnauthorized()
  })
})
