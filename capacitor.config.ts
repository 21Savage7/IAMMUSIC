
import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.musicplayer.app',
  appName: 'Music Player',
  webDir: 'www',
  server: {
    url: 'https://iammusic-1.onrender.com',
    cleartext: false
  }
};

export default config;
