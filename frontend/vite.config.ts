import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
import {readFileSync} from 'node:fs';
const https = process.env.VITE_HTTPS_KEY && process.env.VITE_HTTPS_CERT ? {key:readFileSync(process.env.VITE_HTTPS_KEY),cert:readFileSync(process.env.VITE_HTTPS_CERT)} : undefined;
const proxy={'/api':'http://127.0.0.1:8000','/media':'http://127.0.0.1:8000'};
export default defineConfig({plugins:[react()],server:{https,proxy},preview:{proxy}});
