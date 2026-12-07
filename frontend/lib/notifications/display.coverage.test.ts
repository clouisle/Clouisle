import { describe, expect, it } from 'bun:test'

import { getPauseActionMeta } from './display'

describe('getPauseActionMeta', () => {
  it('extracts pause-request coordinates from an approval notification', () => {
    expect(
      getPauseActionMeta({
        type: 'workflow.pause_pending',
        data: { workflow_id: 'workflow-1', run_id: 'run-1', pause_request_id: 'request-1' },
      }),
    ).toEqual({ workflowId: 'workflow-1', runId: 'run-1', requestId: 'request-1' })
  })

  it('ignores other notification types and incomplete payloads', () => {
    expect(getPauseActionMeta({ type: 'workflow.run_failed', data: {} })).toBeNull()
    expect(
      getPauseActionMeta({ type: 'workflow.pause_pending', data: { workflow_id: 'workflow-1' } }),
    ).toBeNull()
    expect(getPauseActionMeta({ type: 'workflow.pause_pending', data: null })).toBeNull()
  })
})
