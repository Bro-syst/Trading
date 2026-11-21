import { Suspense } from 'react'
import { useRoutes } from 'react-router-dom'
import { useI18n } from '@/core/i18n/useI18n'
import { appRoutes } from '@/core/router/routes'

export function AppRoutes() {
  const { t } = useI18n()
  const element = useRoutes(appRoutes)
  return (
    <Suspense
      fallback={
        <main>
          <p role="status">{t('route_loading_page')}</p>
        </main>
      }
    >
      {element}
    </Suspense>
  )
}
