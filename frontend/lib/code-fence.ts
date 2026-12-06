export interface FenceInfo {
  /** Fence language token (`tsx`, `python`, …); empty when absent. */
  language: string
  /** Explicit title from `title=`, `file=`/`filename=` or a bare filename. */
  title: string | null
}

const LANGUAGE_LABELS: Record<string, string> = {
  bash: 'Shell',
  sh: 'Shell',
  shell: 'Shell',
  zsh: 'Shell',
  console: 'Console',
  powershell: 'PowerShell',
  cmd: 'Command Prompt',
  bat: 'Batch',
  c: 'C',
  cpp: 'C++',
  'c++': 'C++',
  csharp: 'C#',
  cs: 'C#',
  css: 'CSS',
  dart: 'Dart',
  diff: 'Diff',
  dockerfile: 'Dockerfile',
  docker: 'Dockerfile',
  elixir: 'Elixir',
  go: 'Go',
  graphql: 'GraphQL',
  gql: 'GraphQL',
  groovy: 'Groovy',
  haskell: 'Haskell',
  html: 'HTML',
  xml: 'XML',
  java: 'Java',
  js: 'JavaScript',
  javascript: 'JavaScript',
  mjs: 'JavaScript',
  cjs: 'JavaScript',
  jsx: 'JSX',
  json: 'JSON',
  jsonc: 'JSON',
  json5: 'JSON',
  kotlin: 'Kotlin',
  less: 'Less',
  lua: 'Lua',
  markdown: 'Markdown',
  md: 'Markdown',
  mdx: 'MDX',
  mermaid: 'Mermaid',
  mmd: 'Mermaid',
  nginx: 'Nginx',
  objectivec: 'Objective-C',
  perl: 'Perl',
  php: 'PHP',
  plaintext: 'Text',
  text: 'Text',
  txt: 'Text',
  proto: 'Protobuf',
  protobuf: 'Protobuf',
  python: 'Python',
  py: 'Python',
  r: 'R',
  ruby: 'Ruby',
  rb: 'Ruby',
  rust: 'Rust',
  rs: 'Rust',
  scala: 'Scala',
  scss: 'SCSS',
  sass: 'Sass',
  sql: 'SQL',
  swift: 'Swift',
  toml: 'TOML',
  ts: 'TypeScript',
  typescript: 'TypeScript',
  tsx: 'TSX',
  vue: 'Vue',
  yaml: 'YAML',
  yml: 'YAML',
  ini: 'INI',
  env: 'Env',
  makefile: 'Makefile',
  make: 'Makefile',
  svg: 'SVG',
  csv: 'CSV',
  tsv: 'TSV',
  http: 'HTTP',
  cmake: 'CMake',
  asm: 'Assembly',
  wasm: 'WebAssembly',
}

const TITLE_KEYS = new Set(['title', 'file', 'filename', 'name'])

function unquote(value: string) {
  return value.replace(/^["'`]|["'`]$/g, '').trim()
}

/**
 * Parse a fenced-code info string into its language and an optional title.
 *
 * Supports `language title="App.tsx"`, `language:App.tsx`, bare filenames
 * (`tsx src/App.tsx`) and `file=`/`filename=`/`name=` aliases, which is what
 * most Markdown renderers accept for code-block captions.
 */
export function parseFenceInfo(info: string): FenceInfo {
  const trimmed = info.trim()
  if (!trimmed) return { language: '', title: null }

  // Quoted values may contain spaces, so read attributes before tokenizing.
  let title: string | null = null
  const attributePattern = /(?:^|\s)([A-Za-z]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))/g
  for (const match of trimmed.matchAll(attributePattern)) {
    const [, key, doubleQuoted, singleQuoted, plain] = match
    if (!TITLE_KEYS.has(key.toLowerCase())) continue
    const cleaned = unquote(doubleQuoted ?? singleQuoted ?? plain ?? '')
    if (cleaned) {
      title = cleaned
      break
    }
  }

  const strippedAttributes = trimmed.replace(attributePattern, ' ').trim()
  const tokens = strippedAttributes.split(/\s+/).filter(Boolean)
  if (!tokens.length) return { language: '', title }

  const rest: string[] = []

  const [first, ...remaining] = tokens
  const colonIndex = first.indexOf(':')
  let language: string
  if (colonIndex > 0 && !first.includes('=')) {
    language = first.slice(0, colonIndex).trim()
    const colonTitle = unquote(first.slice(colonIndex + 1))
    if (colonTitle) title = colonTitle
  } else {
    language = first
  }
  rest.push(...remaining)

  if (!title) {
    const bareFilename = rest.find(
      (token) => !token.includes('=') && /\.[A-Za-z0-9]+$/.test(token)
    )
    if (bareFilename) title = unquote(bareFilename)
  }

  return { language: unquote(language).toLowerCase(), title }
}

/** Human-readable label for a fence: explicit title, language name, or token. */
export function getFenceLabel(
  language: string,
  title?: string | null,
  textLabel = 'Text'
): string {
  if (title) return title
  if (!language) return ''
  const label = Object.hasOwn(LANGUAGE_LABELS, language)
    ? LANGUAGE_LABELS[language]
    : language.charAt(0).toUpperCase() + language.slice(1)
  return label === 'Text' ? textLabel : label
}

export function hasLanguageLabel(language: string) {
  return Object.hasOwn(LANGUAGE_LABELS, language)
}