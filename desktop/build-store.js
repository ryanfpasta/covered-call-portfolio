// Builds the Microsoft Store package (.appx) with the identity from store-identity.json.
// Usage: node build-store.js   (on Windows; the Windows SDK's makeappx is needed)
const builder = require('electron-builder');
const id = require('./store-identity.json');
const placeholder = /PLACEHOLDER|00000000-0000/.test(JSON.stringify(id));
if (placeholder) console.warn('store-identity.json still has placeholder values: building a test package only.');
builder.build({
  targets: builder.Platform.WINDOWS.createTarget(['appx'], builder.Arch.x64),
  publish: 'never',
  config: {
    appx: {
      identityName: id.identityName,
      publisher: id.publisher,
      publisherDisplayName: id.publisherDisplayName,
      displayName: id.displayName,
      applicationId: 'CoveredCallPortfolio',
      backgroundColor: '#1F4436',
      languages: ['en-CA', 'en-US'],
      artifactName: 'Covered-Call-Portfolio-Store-${version}.appx',
    },
  },
}).then(files => console.log('built', files)).catch(e => { console.error(e); process.exit(1); });
