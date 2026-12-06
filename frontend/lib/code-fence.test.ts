import { describe, expect, test } from 'bun:test'
import { getFenceLabel, hasLanguageLabel, parseFenceInfo } from './code-fence'

describe('parseFenceInfo', () => {
  test('reads a bare language', () => {
    expect(parseFenceInfo('tsx')).toEqual({ language: 'tsx', title: null })
    expect(parseFenceInfo('')).toEqual({ language: '', title: null })
  })

  test('reads title, file and filename attributes', () => {
    expect(parseFenceInfo('tsx title="App.tsx"')).toEqual({
      language: 'tsx',
      title: 'App.tsx',
    })
    expect(parseFenceInfo("py file='main.py'")).toEqual({
      language: 'py',
      title: 'main.py',
    })
    expect(parseFenceInfo('json filename=package.json')).toEqual({
      language: 'json',
      title: 'package.json',
    })
  })

  test('reads colon syntax and bare filenames', () => {
    expect(parseFenceInfo('tsx:src/App.tsx')).toEqual({
      language: 'tsx',
      title: 'src/App.tsx',
    })
    expect(parseFenceInfo('python src/main.py')).toEqual({
      language: 'python',
      title: 'src/main.py',
    })
    expect(parseFenceInfo('bash deploy.sh --verbose')).toEqual({
      language: 'bash',
      title: 'deploy.sh',
    })
  })

  test('does not treat a version token as a title', () => {
    expect(parseFenceInfo('diff v2')).toEqual({ language: 'diff', title: null })
  })
})

describe('getFenceLabel', () => {
  test('prefers an explicit title', () => {
    expect(getFenceLabel('tsx', 'App.tsx')).toBe('App.tsx')
  })

  test('maps common languages to readable labels', () => {
    expect(getFenceLabel('tsx')).toBe('TSX')
    expect(getFenceLabel('py')).toBe('Python')
    expect(getFenceLabel('bash')).toBe('Shell')
    expect(getFenceLabel('cpp')).toBe('C++')
  })

  test('falls back to a capitalized token and empty for no language', () => {
    expect(getFenceLabel('zig')).toBe('Zig')
    expect(getFenceLabel('')).toBe('')
  })

  test('translates the descriptive text label at the display boundary', () => {
    expect(getFenceLabel('text', undefined, '文本')).toBe('文本')
    expect(getFenceLabel('txt', undefined, '文本')).toBe('文本')
  })

  test('ignores inherited object keys', () => {
    expect(getFenceLabel('__proto__')).toBe('__proto__')
    expect(hasLanguageLabel('__proto__')).toBe(false)
    expect(hasLanguageLabel('constructor')).toBe(false)
    expect(hasLanguageLabel('tsx')).toBe(true)
  })
})