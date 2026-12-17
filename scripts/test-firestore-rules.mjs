// Run via firebase emulators:exec --only firestore --project demo-13f "node scripts/test-firestore-rules.mjs"
import assert from 'node:assert/strict'

const host = process.env.FIRESTORE_EMULATOR_HOST
assert.match(host ?? '', /^(localhost|127\.0\.0\.1):\d+$/)
const root = `http://${host}/v1/projects/demo-13f/databases/(default)/documents`
const snapshot = 'datasets/v2-' + 'a'.repeat(32)
const paths = [
  'meta/latest', `${snapshot}/meta/symbols`, 'ownership/feed', 'ownership_investors/123',
  'ownership_issuers/A', 'ownership_issuers/_SEC' + 'B'.repeat(24), 'ownership_issuers/_ISSUER0000000001',
  'insider/feed', 'insider/clusters', 'insider_people/123', 'insider_issuers/A',
  'quarterly/index', 'quarterly/2026-06-30',
  ...['managers', 'manager_quarters', 'stocks', 'stock_quarters', 'signals'].map(c => `${snapshot}/${c}/A`),
]
async function check(path, method, status) {
  const response = await fetch(`${root}/${path}`, { method })
  assert.equal(response.status, status, `${method} ${path} returned ${response.status}`)
}
for (const path of paths) {
  await check(path, 'GET', 404) // allowed, empty emulator
  await check(path, 'DELETE', 403)
  await check(path.slice(0, path.lastIndexOf('/')), 'GET', 403)
}
for (const path of [
  'private/symbol_key', 'securities/AAA000000', 'ownership_issuers/_AAA000000',
  'meta/holder_counts', `${snapshot}/meta/holder_counts`, 'datasets/old/meta/symbols',
  'ownership/feed/private/secret', 'insider/other', 'meta/unpublished',
]) await check(path, 'GET', 403)
