# Prova di Bohème Scout: trovare artisti per una open call vera

Questa guida è per Simone: in quattro passi si lancia Bohème Scout sul Mac su un bando reale
e si legge la coda di candidature che ne esce. Tutto è in sola lettura: niente login, like o follow,
nessun invio a Notion o all'admin. Il comando scarica dati pubblici in `data/` (esclusa da git) e
scrive due file, nient'altro.

## Il caso reale: GFI #14, Premio Luigi Ghirri 2027, «Reti/Networks»

- **Ente:** Comune di Reggio Emilia, Giovane Fotografia Italiana, con Fondazione Luigi Ghirri e
  Istituto Italiano di Cultura di Stoccolma.
- **Bando:** <https://gfi.comune.re.it/open-call-gfi14-premio-luigi-ghirri-2027/>
  (annuncio: <https://gfi.comune.re.it/e-aperta-lopen-call-gfi-14-premio-luigi-ghirri-2027-reti-networks/>).
- **Scadenza:** 6 gennaio 2027, ore 23:59 (letto l'11 dicembre 2026).
- **Requisiti:** fotografia (anche con altri media, purché prevalga la fotografia); under 35, nate e nati
  dopo il 22 aprile 1991; italiani, anche residenti all'estero, o stranieri residenti in Italia.
- **Tema:** le reti di relazioni, i legami sociali, la comunità prima dell'individuo; la fotografia come
  spazio di relazione e partecipazione.

Il brief usato dal comando è [`briefs/gfi_2027_reti_networks.md`](../briefs/gfi_2027_reti_networks.md):
riassume il bando con parole nostre e cita il link ufficiale.

## I passi

1. **Apri il Terminale nella cartella del progetto** (quella con `README.md`).

2. **Lancia un solo comando:**

   ```sh
   make prova
   ```

   (equivale a `bash scripts/prova.sh`; per un altro bando: `bash scripts/prova.sh briefs/altro.md`).
   Lo script fa da solo il setup:
   - crea l'ambiente Python `.venv` e installa il progetto (serve Python 3.10 o più recente);
   - installa Ollama con Homebrew se manca, lo avvia e scarica il modello `nomic-embed-text`
     (circa 270 MB, solo la prima volta). Se Ollama non si può usare, il comando continua con le sole
     parole chiave e lo dice;
   - la prima volta scarica i dati pubblici da Wikidata (mirror QLever) e un campione di Getty ULAN,
     rispettando robots.txt e una richiesta al secondo per sito. Servono una decina di minuti, poi resta
     tutto in cache in `data/`. Per il campione completo usato nelle valutazioni: `make data`;
   - se manca `data/derived/matcher_model.json` (checkout pulito), lo calcola con `eval-match`: circa
     1-2 minuti, solo la prima volta, tutto in locale;
   - legge il brief, filtra chi rispetta i requisiti, scarica l'inizio della voce Wikipedia dei candidati
     migliori e confronta il loro lavoro con il tema, poi scrive la coda.

   Con dati e modello già scaricati, il comando ha impiegato circa 20 secondi.

3. **Guarda cosa deve comparire nel Terminale.** Le ultime righe sono più o meno queste:

   ```text
   == 5/5 Coda per il bando: briefs/gfi_2027_reti_networks.md
   brief: disciplines=['photography'] area=['Italy'] age=up to 35 years old theme=['community', 'social', ...]
    1. 0.63  Alex Marè  — works in photography (role: photographer); citizenship: Italy (Italy); born 1995, ...
   ...
   27 candidates (2 with dates to check) -> data/out/opencall/2026-12-11-gfi-14-premio-luigi-ghirri-2027-reti-net/review_queue.json and ...review_queue.md
   nothing was sent anywhere

   Coda da leggere: data/out/opencall/2026-12-11-gfi-14-premio-luigi-ghirri-2027-reti-net/review_queue.md
   ```

   Alla fine il file Markdown si apre da solo.

4. **Leggi la coda** (`review_queue.md`, in italiano). Per ogni candidatura ci sono il punteggio di aderenza
   al bando, i motivi, gli avvisi sulle date e le fonti da controllare prima di contattare qualcuno. Lo stesso
   contenuto, in inglese e con lo schema stabile, è in `review_queue.json`. Ogni voce parte con stato `pending`.

## L'estratto della coda ottenuta (11 dicembre 2026)

Comando lanciato: `make prova`, con Ollama attivo. Testo copiato dal file `review_queue.md`, solo tagliato.

```markdown
# Coda di revisione: GFI #14 | Premio Luigi Ghirri 2027 — Reti/Networks

Generata il 2026-12-11T02:03:33+00:00 · 27 candidature · stato di ogni voce: `pending`.
Il punteggio misura l'aderenza al bando, non il valore artistico. Verificare sempre le fonti prima di contattare qualcuno.

## Come è stato letto il bando

- **Tema:** reti di relazioni, legami sociali e comunità; la collettività prima dell'individuo; la fotografia come spazio di relazione, partecipazione e collaborazione.
- **Parole chiave del tema:** community, social, relationships, collective, participation, collaboration, network, comunità, relazioni, partecipazione
- **Discipline:** fotografia
- **Area:** Italia
- **Età / carriera:** fino a 35 anni (nate/i dal 1991 in poi)
- **Affinità di testo:** nomic-embed-text (Ollama, local), best sentence vs brief theme

## Candidature

⚠ 2 candidature hanno date da verificare (in fondo alla coda, perché il bando ha un limite d'età).

### 1. Alex Marè — 0,63, nata/o nel 1995

- lavora con fotografia (ruolo: photographer)
- cittadinanza: Italy (Italia)
- nata/o nel 1995, rientra nella fascia d'età
- tema non valutabile: nessun testo esteso sul lavoro
- Fonti: [wikidata Q110839487](https://www.wikidata.org/wiki/Q110839487)
- Sito: https://www.alexmare.com

### 2. Etna Scorza — 0,63, nata/o nel 1991

- lavora con fotografia (ruolo: photographer)
- cittadinanza: Italy (Italia)
- nata/o nel 1991, rientra nella fascia d'età
- tema non valutabile: nessun testo esteso sul lavoro
- Fonti: [wikidata Q96376006](https://www.wikidata.org/wiki/Q96376006)
- Sito: https://www.etnascorza.com

[...]

### 26. Marco Secchi — 0,73, nata/o nel 2000 ⚠ date da verificare

- lavora con fotografia (ruolo: photographer)
- la descrizione cita Italia
- nata/o nel 2000, rientra nella fascia d'età
- tema «social» (Wikipedia (en)): «He works for Getty Images, worked for Corbis and specializes in political and social events, establishing himself as a significant voice in visual storytelling,»
- ⚠ **Da verificare:** il testo cita attività nel 1980, prima dei 12 anni se nata/o nel 2000: «He began his career as a photographer in 1980 [...]»
- Fonti: [wikidata Q23762143](https://www.wikidata.org/wiki/Q23762143) · [Wikipedia (en)](https://en.wikipedia.org/wiki/Marco_Secchi)

### 27. Lorenzo Casali — 0,66, nata/o nel 2000 ⚠ date da verificare

- lavora con fotografia (ruolo: photographers)
- cittadinanza: Italy (Italia)
- nata/o nel 2000, rientra nella fascia d'età
- rappresentata/o da Light Cone
- tema non valutabile: nessun testo esteso sul lavoro
- ⚠ **Da verificare:** le fonti non concordano sull'anno di nascita: 1980 vs 2000
- Fonti: [wikidata Q15726271](https://www.wikidata.org/wiki/Q15726271) · [ulan 500691272](http://vocab.getty.edu/page/ulan/500691272)
```

## Come leggere questo risultato

- **I requisiti funzionano.** Tutti i 27 candidati fanno fotografia, sono italiani e risultano nati dal 1991
  in poi. Chi è nato nel 1990 resta fuori: il limite d'età del bando è rigido.
- **Le date dubbie non salgono in cima.** Marco Secchi avrebbe il punteggio più alto, ma Wikidata lo dà nato
  nel 2000 mentre Wikipedia racconta un'attività dal 1980. Con un limite d'età, l'idoneità dipende proprio
  da quella data, quindi la coda lo mette in fondo con l'avviso invece di proporlo per primo.
- **Il tema, per ora, decide poco su questo bando.** 25 candidati su 27 non hanno una voce Wikipedia: il tema
  risulta «non valutabile» e l'ordine lo fanno disciplina, paese ed età, quindi molti punteggi sono uguali
  (0,63): senza testo esteso il tema vale sempre lo stesso contributo neutro (0,2, nel codice
  `_theme` in `agent/opendata/affinity.py`), quindi non distingue tra loro i candidati senza voce Wikipedia.
  È un limite noto, non un errore: la coda lo dichiara con «tema non valutabile». Però 16 dei 27 hanno un sito ufficiale su Wikidata (`Sito:`). Il passo successivo legge quei siti,
  sempre in sola lettura, per rendere valutabile il tema.
- **La coda è un punto di partenza, non una selezione.** Prima di contattare qualcuno, apri le fonti e il sito.
  Controlla anche i requisiti che i dati pubblici non coprono, come la residenza degli stranieri in Italia o
  la data esatta di nascita.

## Se qualcosa non va

- *`Serve Python 3.10 o più recente`*: `brew install python`, poi rilancia `make prova`.
- *`warning: ... continuing with theme keywords only`*: Ollama non risponde. Avvialo con `ollama serve` in un
  altro Terminale e rilancia, oppure accetta la coda con le sole parole chiave.
- *Il download si ferma per un errore di rete*: rilancia lo stesso comando, riparte dalla cache.
