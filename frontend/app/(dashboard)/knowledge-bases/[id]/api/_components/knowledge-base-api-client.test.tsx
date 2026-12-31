import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const push = mock(() => {})
const router = { push }
const getKnowledgeBase = mock(() => Promise.resolve({ id: 'kb-1', name: 'Docs' }))

mock.module('@/lib/navigation', () => ({
  useRouter: () => router,
}))
mock.module('@/lib/api', () => ({
  adminKnowledgeBasesApi: { getKnowledgeBase },
}))
mock.module('@/components/knowledge-bases/kb-api-access-content', () => ({
  KbApiAccessContent: ({ knowledgeBase }: { knowledgeBase: { id: string } }) => (
    <div data-kb={knowledgeBase.id} />
  ),
}))
mock.module('../../../../api-keys/_components/api-key-dialog', () => ({
  APIKeyDialog: () => null,
}))
mock.module('../../../../api-keys/_components/show-key-dialog', () => ({
  ShowKeyDialog: () => null,
}))
mock.module('lucide-react', () => ({ Loader2: () => null }))

const { KnowledgeBaseApiClient } = await import('./knowledge-base-api-client')

// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | null = null

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = null
  push.mockClear()
  getKnowledgeBase.mockReset()
})

test('renders the loaded knowledge base', async () => {
  getKnowledgeBase.mockResolvedValue({ id: 'kb-1', name: 'Docs' })
  await act(async () => {
    renderer = create(<KnowledgeBaseApiClient knowledgeBaseId="kb-1" />)
  })

  expect(renderer!.root.findAllByProps({ 'data-kb': 'kb-1' })).toHaveLength(1)
  expect(push).not.toHaveBeenCalled()
})

test('a failure after unmount does not redirect', async () => {
  const { promise, reject } = Promise.withResolvers<{
    id: string
    name: string
  }>()
  getKnowledgeBase.mockImplementation(() => promise)

  await act(async () => {
    renderer = create(<KnowledgeBaseApiClient knowledgeBaseId="kb-1" />)
  })
  act(() => renderer!.unmount())
  renderer = null

  await act(async () => {
    reject(new Error('late failure'))
    await Promise.resolve()
  })

  expect(push).not.toHaveBeenCalled()
})
