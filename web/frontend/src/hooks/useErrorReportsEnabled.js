import { useQuery } from '@tanstack/react-query'
import { publicApi } from '../services/api'
import { takeInlineJson } from '../lib/inlineData'

/**
 * Is reader error reporting switched on? (Settings → Reader error reports.)
 *
 * One shared query key, seeded from inlined #site-data on SSR pages so crawlers
 * and first-paint loads fire no extra XHR. Defaults to `true` while in flight
 * and on error: the server refuses the POST anyway, and hiding the button on a
 * transient network blip would be the worse failure.
 */
export function useErrorReportsEnabled() {
  const inlineSite = takeInlineJson('site-data')
  const hasInline = typeof inlineSite?.data?.error_reports_enabled === 'boolean'
  const { data } = useQuery({
    queryKey: ['error-reports-enabled'],
    queryFn: () => publicApi.getErrorReportsEnabled(),
    ...(hasInline
      ? {
          initialData: { enabled: inlineSite.data.error_reports_enabled },
          initialDataUpdatedAt: inlineSite.at,
        }
      : {}),
    staleTime: 10 * 60 * 1000,
    retry: false,
  })
  return data?.enabled !== false
}
