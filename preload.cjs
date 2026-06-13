const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('synapseAPI', {
  platform: process.platform,
  version: process.env.npm_package_version || 'unknown',
});
