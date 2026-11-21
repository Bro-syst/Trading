import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { QRCodeSVG } from 'qrcode.react'
import { clientApi, type TotpState } from '@/core/api/clientApi'
import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import { useI18n } from '@/core/i18n/useI18n'
import { ConfirmDialog } from '@/shared/ConfirmDialog'

const totpQueryKey = ['client-auth', 'totp'] as const

export function ClientTotpPanel() {
  const { t } = useI18n()
  const queryClient = useQueryClient()
  const [state, setState] = useState<TotpState | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirmCode, setConfirmCode] = useState('')
  const [disableCode, setDisableCode] = useState('')
  const [disableConfirm, setDisableConfirm] = useState(false)
  const disableCodeRef = useRef<HTMLInputElement | null>(null)
  const totpQuery = useQuery({
    queryKey: totpQueryKey,
    queryFn: async ({ signal }) => {
      try {
        return await clientApi.totpStatus(signal)
      } catch (cause) {
        throw projectApiError(cause)
      }
    },
  })

  useEffect(() => {
    if (totpQuery.data) setState(totpQuery.data)
  }, [totpQuery.data])

  const queryError = totpQuery.error ? safeErrorMessage(totpQuery.error, 'general', t) : ''
  const visibleError = error || queryError
  const load = async () => {
    setError('')
    await totpQuery.refetch()
  }

  const begin = async () => {
    setPending(true)
    setError('')
    setNotice('')
    try {
      // Provisioning data remains component-local and never enters shared cache.
      setState(await clientApi.beginTotpEnrollment())
    } catch (cause) {
      setError(safeErrorMessage(cause, 'general', t))
    } finally {
      setPending(false)
    }
  }

  const confirm = async (event: FormEvent) => {
    event.preventDefault()
    if (state?.kind !== 'pending' || !state.provisioning || !/^\d{6,8}$/.test(confirmCode)) {
      setError(t('auth_invalid_code_input'))
      return
    }
    setPending(true)
    setError('')
    const enrollmentId = state.enrollmentId
    const submittedCode = confirmCode
    setConfirmCode('')
    try {
      const next = await clientApi.confirmTotpEnrollment(enrollmentId, submittedCode)
      setState(next)
      queryClient.setQueryData(totpQueryKey, next)
      setNotice(t('totp_enabled'))
    } catch (cause) {
      if (projectApiError(cause).code === 'totp_enrollment_invalid') setState(null)
      setError(safeErrorMessage(cause, 'login', t))
    } finally {
      setPending(false)
    }
  }

  const disable = async () => {
    if (!/^\d{6,8}$/.test(disableCode)) {
      setError(t('auth_invalid_code_input'))
      return
    }
    setPending(true)
    setError('')
    const code = disableCode
    setDisableCode('')
    try {
      const next = await clientApi.disableTotp(code)
      setState(next)
      queryClient.setQueryData(totpQueryKey, next)
      setDisableConfirm(false)
      setNotice(t('totp_disabled'))
    } catch (cause) {
      setError(safeErrorMessage(cause, 'login', t))
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="card" aria-labelledby="totp-title">
      <h2 id="totp-title">{t('totp_title')}</h2>
      {totpQuery.isPending && <p>{t('totp_loading')}</p>}
      {visibleError && <p role="alert">{visibleError}</p>}
      {notice && <p role="status">{notice}</p>}
      {!totpQuery.isPending && !state && (
        <button
          type="button"
          onClick={() => {
            void load()
          }}
        >
          {t('totp_retry')}
        </button>
      )}
      {state?.kind === 'disabled' && (
        <button
          type="button"
          disabled={pending}
          onClick={() => {
            void begin()
          }}
        >
          {t('totp_setup')}
        </button>
      )}
      {state?.kind === 'pending' && !state.provisioning && (
        <div>
          <p>{t('totp_pending_without_material')}</p>
          <button
            type="button"
            disabled={pending}
            onClick={() => {
              void begin()
            }}
          >
            {t('totp_replace_setup')}
          </button>
        </div>
      )}
      {state?.kind === 'pending' && state.provisioning && (
        <div className="totp-setup">
          <QRCodeSVG value={state.provisioning.uri} title={t('totp_qr_title')} />
          <p>{t('totp_manual_key')}</p>
          <code>{state.provisioning.manualKey}</code>
          <p>
            {t('totp_expires')}: <time dateTime={state.expiresAt}>{state.expiresAt}</time>
          </p>
          <form
            onSubmit={(event) => {
              void confirm(event)
            }}
          >
            <label>
              {t('totp_confirmation_code')}
              <input
                inputMode="numeric"
                value={confirmCode}
                onChange={(event) => setConfirmCode(event.target.value.trim())}
              />
            </label>
            <button type="submit" disabled={pending}>
              {pending ? t('totp_confirming') : t('totp_confirm')}
            </button>
          </form>
        </div>
      )}
      {state?.kind === 'enabled' && (
        <div>
          <p>{t('totp_active')}</p>
          <button
            type="button"
            onClick={() => {
              setDisableConfirm(true)
              setError('')
              setNotice('')
            }}
          >
            {t('totp_disable')}
          </button>
        </div>
      )}
      <ConfirmDialog
        isOpen={disableConfirm}
        title={t('totp_disable')}
        description={t('totp_disable_confirm')}
        confirmLabel={t('totp_confirm_disable')}
        isSubmitting={pending}
        initialFocusRef={disableCodeRef}
        onConfirm={disable}
        onCancel={() => {
          setDisableConfirm(false)
          setDisableCode('')
        }}
      >
        <label>
          {t('totp_current_code')}
          <input
            ref={disableCodeRef}
            disabled={pending}
            inputMode="numeric"
            value={disableCode}
            onChange={(event) => setDisableCode(event.target.value.trim())}
          />
        </label>
      </ConfirmDialog>
    </section>
  )
}
