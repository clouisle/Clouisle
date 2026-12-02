export default {
  presets: ['next-intl'],
  // Each JSON file already contains its top-level message keys.
  resources: [{ pattern: 'i18n/{locale}/*.json' }],
  usage: {
    exclude: ['i18n/types/**', '**/*.test.*', '**/*.spec.*'],
  },
}
