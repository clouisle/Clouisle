import { describe, expect, test } from 'bun:test'

import { agentTaskDeleteDecision } from './agent-task-actions'

describe('agent task delete policy', () => {
  test('always asks for confirmation first', () => {
    expect(
      agentTaskDeleteDecision({ status: 'completed', canManage: true, confirmed: false }),
    ).toBe('confirm')
    expect(
      agentTaskDeleteDecision({ status: 'running', canManage: true, confirmed: false }),
    ).toBe('confirm')
  })

  test('a manager may delete a running task after confirmation', () => {
    expect(
      agentTaskDeleteDecision({ status: 'running', canManage: true, confirmed: true }),
    ).toBe('delete')
    expect(
      agentTaskDeleteDecision({ status: 'waiting_approval', canManage: true, confirmed: true }),
    ).toBe('delete')
  })

  test('a caller who cannot cancel may not delete a running block', () => {
    for (const status of [
      'queued',
      'running',
      'waiting_input',
      'waiting_approval',
      'cancelling',
    ]) {
      expect(
        agentTaskDeleteDecision({ status, canManage: false, confirmed: true }),
      ).toBe('blocked')
    }
  })

  test('terminal blocks can be deleted without task-management rights', () => {
    for (const status of ['completed', 'failed', 'cancelled', 'interrupted']) {
      expect(
        agentTaskDeleteDecision({ status, canManage: false, confirmed: true }),
      ).toBe('delete')
    }
  })

  test('unknown or missing status is treated as terminal', () => {
    expect(
      agentTaskDeleteDecision({ status: undefined, canManage: false, confirmed: true }),
    ).toBe('delete')
  })
})
