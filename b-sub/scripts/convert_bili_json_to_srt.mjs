#!/usr/bin/env node

import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';

function formatTimestamp(seconds) {
  const totalMilliseconds = Math.max(0, Math.round(seconds * 1000));
  const hours = Math.floor(totalMilliseconds / 3_600_000);
  const minutes = Math.floor((totalMilliseconds % 3_600_000) / 60_000);
  const secs = Math.floor((totalMilliseconds % 60_000) / 1000);
  const milliseconds = totalMilliseconds % 1000;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')},${String(milliseconds).padStart(3, '0')}`;
}

function sanitizeFilename(filename) {
  return filename.replace(/[\\/:*?"<>|\r\n]/g, '_').replace(/\s+/g, ' ').trim();
}

function toSrt(subtitle) {
  const body = [...(subtitle.body ?? [])]
    .filter((item) => String(item.content ?? '').trim().length > 0)
    .sort((left, right) => left.from - right.from || left.to - right.to);
  return body
    .map((item, index) => {
      const timestamp = `${formatTimestamp(item.from)} --> ${formatTimestamp(item.to)}`;
      const text = String(item.content ?? '')
        .replace(/\r\n?/g, '\n')
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean)
        .join('\n');
      const cue = [String(index + 1), timestamp, text].filter((line) => line.length > 0);
      if (cue.length !== 3) {
        throw new Error(`Cue ${index + 1} has no subtitle text`);
      }
      return `${cue.join('\n')}\n`;
    })
    .join('\n');
}

async function main() {
  const inputDirectory = path.resolve(process.argv[2] ?? 'bili_subs');
  const outputDirectory = path.resolve(process.argv[3] ?? path.join(inputDirectory, 'srt'));
  await mkdir(outputDirectory, { recursive: true });

  const entries = await readdir(inputDirectory, { withFileTypes: true });
  const jsonFiles = entries
    .filter((entry) => entry.isFile() && entry.name.endsWith('.json') && entry.name !== 'subtitles.json')
    .map((entry) => entry.name)
    .sort((left, right) => left.localeCompare(right, 'zh-Hans-CN', { numeric: true }));

  const manifest = [];
  for (const filename of jsonFiles) {
    const sourcePath = path.join(inputDirectory, filename);
    const subtitle = JSON.parse(await readFile(sourcePath, 'utf8'));
    if (!Array.isArray(subtitle.body)) {
      throw new Error(`Missing body array: ${sourcePath}`);
    }

    const outputFilename = `${sanitizeFilename(filename.slice(0, -'.json'.length))}.srt`;
    await writeFile(path.join(outputDirectory, outputFilename), toSrt(subtitle), { encoding: 'utf8' });
    manifest.push({ source: filename, output: outputFilename, cues: subtitle.body.length });
  }

  await writeFile(path.join(outputDirectory, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  console.log(`Converted ${manifest.length} subtitle files to ${outputDirectory}`);
}

await main();