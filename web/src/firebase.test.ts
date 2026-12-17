import { afterEach, expect, it, vi } from 'vitest'

const { init, db } = vi.hoisted(() => ({ init: vi.fn(), db: vi.fn() }))
vi.mock('firebase/app', () => ({ initializeApp: () => 'app' }))
vi.mock('firebase/firestore/lite', () => ({ getFirestore: db }))
vi.mock('firebase/app-check', () => ({
  initializeAppCheck: init,
  ReCaptchaEnterpriseProvider: class {
    key: string
    constructor(key: string) { this.key = key }
  },
}))

async function load(key: string) {
  for (const name of ['API_KEY', 'PROJECT_ID', 'APP_ID']) vi.stubEnv('VITE_FIREBASE_' + name, 'demo')
  vi.stubEnv('VITE_RECAPTCHA_ENTERPRISE_SITE_KEY', key)
  await import('./firebase')
}

afterEach(() => {
  vi.unstubAllEnvs()
  vi.clearAllMocks()
  vi.resetModules()
})

it('initializes App Check before Firestore when configured', async () => {
  await load('demo-key')
  expect(init).toHaveBeenCalledWith('app', {
    provider: expect.objectContaining({ key: 'demo-key' }),
    isTokenAutoRefreshEnabled: true,
  })
  expect(init).toHaveBeenCalledBefore(db)
})

it('keeps local development working without a site key', async () => {
  await load('')
  expect(init).not.toHaveBeenCalled()
  expect(db).toHaveBeenCalledWith('app')
})
