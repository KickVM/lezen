"use client";
import { useSyncExternalStore } from "react";
import {
  READER_FONTS,
  TEXT_SIZES,
  applyReaderPrefs,
  parseReaderPrefsKey,
  readReaderPrefsKey,
  subscribeReaderPrefs,
} from "@/lib/reader-prefs";

const SERVER_KEY = "m:sans";

/** Tekstgrootte en letter voor artikelen in de lezer, met een voorbeeld dat direct meeverandert. */
export function ReaderSettings() {
  const key = useSyncExternalStore(subscribeReaderPrefs, readReaderPrefsKey, () => SERVER_KEY);
  const prefs = parseReaderPrefsKey(key);
  return (
    <div className="reader-settings">
      <div className="reader-settings-row">
        <span className="reader-settings-label" id="tekstgrootte-label">Tekstgrootte</span>
        <div className="theme-toggle reader-choice" role="radiogroup" aria-labelledby="tekstgrootte-label">
          {TEXT_SIZES.map(({ value, label }) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={prefs.size === value}
              onClick={() => applyReaderPrefs({ size: value })}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="reader-settings-row">
        <span className="reader-settings-label" id="letter-label">Letter</span>
        <div className="theme-toggle reader-choice" role="radiogroup" aria-labelledby="letter-label">
          {READER_FONTS.map(({ value, label }) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={prefs.font === value}
              onClick={() => applyReaderPrefs({ font: value })}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <p className="reader-settings-label">Voorbeeld</p>
      <div className="reading-article-text reader-preview">
        <p>
          Zo ziet een artikel eruit in de lezer. De gemeente presenteert vandaag de plannen voor een
          nieuwe brug over het water; bewoners kunnen tot het voorjaar reageren.
        </p>
      </div>
    </div>
  );
}
