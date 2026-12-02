export default {
  presets: ['python-gettext'],
  resources: [{ pattern: 'app/locales/{locale}/LC_MESSAGES/messages.po' }],
  usage: {
    include: ['app/**/*.py'],
    regex: [
      {
        extensions: ['py'],
        patterns: [
          String.raw`(?<!\w)t\(\s*["']([a-z][a-z0-9_]*)["'](?=\s*[,\)])`,
          String.raw`\bmsg_key\s*=\s*["']([a-z][a-z0-9_]*)["']`,
        ],
      },
    ],
  },
}
