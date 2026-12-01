import { DecimalPipe } from '@angular/common';
import {
  Component, ElementRef, OnDestroy, OnInit, computed, inject, signal, viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import {
  Api, Etat, Mesure, NIVEAUX, Toasts, fmt, fmtDateHeure, fmtHeure, messageErreur, nombre,
} from '../api';

type Jour = { date: string; nb: number; duree_min: number; niveau_max: number };

const PERIODE_MS = 5000;
const LIBELLES = ['alerte', 'sévère', 'critique'];

@Component({
  selector: 'app-tableau-de-bord',
  imports: [RouterLink, DecimalPipe],
  templateUrl: './tableau-de-bord.html',
})
export class TableauDeBord implements OnInit, OnDestroy {
  private api = inject(Api);
  private toasts = inject(Toasts);

  private canvasTemp = viewChild.required<ElementRef<HTMLCanvasElement>>('grapheTemp');
  private canvasHum = viewChild.required<ElementRef<HTMLCanvasElement>>('grapheHum');
  private canvasInc = viewChild.required<ElementRef<HTMLCanvasElement>>('grapheInc');

  readonly NIVEAUX = NIVEAUX;
  readonly ARC = Math.PI * 90;
  readonly fmt = fmt;
  readonly fmtHeure = fmtHeure;
  readonly fmtDateHeure = fmtDateHeure;

  etat = signal<Etat | null>(null);
  jours = signal<Jour[]>([]);
  nGraphe = signal(60);
  maj = signal('--:--:--');
  maintenant = signal(Date.now());
  sonActif = signal(false);
  tempsReel = signal(false);
  envoi = signal(false);
  bulle = signal<{ x: number; y: number; m: Mesure } | null>(null);
  /** temperature recue en direct (MQTT WebSocket) avant le prochain rafraichissement */
  tempDirect = signal<number | null>(null);

  private minuteries: ReturnType<typeof setInterval>[] = [];
  private audio: AudioContext | null = null;
  private points: { x: number; m: Mesure }[] = [];
  private barres: { x: number; largeur: number; j: Jour }[] = [];
  private ancienIncident: number | null | undefined = undefined;
  private ancienNiveau = 0;
  private enLigne: boolean | null = null;
  private dernierId: number | null = null;
  private clientMqtt: any = null;

  /* ------------------------------------------------------------ valeurs derivees */
  conf = computed(() => this.etat()?.config);
  stats = computed(() => this.etat()?.stats_24h);
  carte = computed(() => (this.etat()?.mqtt?.topic_led || 'devices/esp8266-001/').split('/')[1]);
  derniere = computed(() => {
    const m = this.etat()?.derniere ?? null;
    const t = this.tempDirect();
    return m && t !== null ? { ...m, temp: t } : m;
  });
  horsPlage = computed(() => {
    const m = this.derniere(), c = this.conf();
    if (!m || !c || m.temp === null) return false;
    return m.incident || m.temp < c.temp_min || m.temp > c.temp_max;
  });
  niveauBandeau = computed(() => Math.max(1, this.etat()?.incident?.niveau ?? 1));
  dernieresMesures = computed(() => (this.etat()?.mesures ?? []).slice(-8).reverse());

  muet = computed(() => {
    const m = this.derniere(), c = this.conf();
    if (!m || !c) return false;
    return (this.maintenant() - new Date(m.dt).getTime()) / 1000 > c.hors_ligne_apres_s;
  });
  depuis = computed(() => {
    const m = this.derniere();
    if (!m) return 'Dernière donnée : --';
    const s = Math.max(0, Math.round((this.maintenant() - new Date(m.dt).getTime()) / 1000));
    return `Dernière donnée il y a ${s} s` + (this.muet() ? ' · capteur muet' : '');
  });

  jauge = computed(() => {
    const c = this.conf() ?? { temp_min: 2, temp_max: 8 };
    const t = this.derniere()?.temp ?? c.temp_min;
    const lo = Math.min(-5, c.temp_min - 5), hi = Math.max(25, c.temp_max + 10);
    const frac = (v: number) => Math.min(1, Math.max(0, (v - lo) / (hi - lo)));
    const arcZone = Math.PI * 104, a = frac(c.temp_min) * arcZone, b = frac(c.temp_max) * arcZone;
    return {
      lo, hi,
      zoneDash: `${Math.max(0.1, b - a)} ${arcZone * 2}`,
      zoneOffset: -a,
      offset: this.ARC * (1 - frac(t)),
      angle: -90 + frac(t) * 180,
    };
  });

  operateurs = computed(() => {
    const e = this.etat(), m = this.derniere();
    const seuils = e ? [e.config.seuil_op1, e.config.seuil_op2, e.config.seuil_op3] : [1, 3, 5];
    return [1, 2, 3].map((n) => ({
      niveau: n,
      libelle: LIBELLES[n - 1],
      seuil: seuils[n - 1],
      actif: !!m && !!(m as any)['op' + n],
      noms: (e?.operateurs.find((o) => o.niveau === n)?.noms ?? []).join(', '),
    }));
  });
  escaladeTexte = computed(() => {
    const actifs = this.operateurs().filter((o) => o.actif).map((o) => 'op' + o.niveau);
    return actifs.length ? actifs.join(', ') + ' sollicité(s)' : 'aucun opérateur sollicité';
  });
  progressionEscalade = computed(() => {
    const e = this.etat(), m = this.derniere();
    return e && m ? Math.min(100, (100 * m.compteur) / e.config.seuil_op3) : 0;
  });

  prevision = computed(() => {
    const p = this.etat()?.prevision, c = this.conf();
    const r = { titre: 'Analyse en cours', texte: 'Au moins 8 mesures sont nécessaires pour une prévision fiable.',
      classe: '', angle: 0, pente: '--', r2: '--', p30: '--' };
    if (!p || !c) return r;
    if (p.pente_c_par_min === null) return { ...r, titre: 'Données insuffisantes' };
    r.angle = Math.max(-60, Math.min(60, -p.pente_c_par_min * 120));
    r.classe = p.tendance === 'hausse' ? 'hausse' : p.tendance === 'baisse' ? 'baisse' : '';
    r.pente = (p.pente_c_par_min >= 0 ? '+' : '') + nombre(p.pente_c_par_min, 2) + ' °C/min';
    r.r2 = nombre(p.r2, 2);
    const p30 = p.temp_dans_30_min;
    r.p30 = p30 !== null && p30 >= -20 && p30 <= 60 ? fmt(p30, ' °C') : p.pente_c_par_min > 0 ? '> 60 °C' : '< -20 °C';
    const limite = p.seuil_vise === 'max' ? c.temp_max : c.temp_min;
    const t = this.derniere()?.temp ?? null;
    if (t !== null && (t < c.temp_min || t > c.temp_max)) {
      r.classe = 'danger';
      r.titre = 'Hors plage : incident en cours';
      r.texte = (p.tendance === 'baisse' && t > c.temp_max) || (p.tendance === 'hausse' && t < c.temp_min)
        ? 'La tendance ramène la température vers la plage normale.' : "La tendance s'écarte de la plage normale.";
    } else if (p.prevision_min !== null && p.fiable) {
      const proche = p.prevision_min <= 15;
      if (proche) r.classe = 'danger';
      const delai = p.prevision_min >= 1 ? Math.round(p.prevision_min) + ' min'
        : Math.max(1, Math.round(p.prevision_min * 60)) + ' s';
      r.titre = `Dépassement de ${limite} °C prévu dans ${delai}`;
      r.texte = proche ? 'Alerte prédictive envoyée : intervenir avant la rupture de la chaîne du froid.'
        : 'Tendance sous surveillance.';
    } else if (p.tendance === 'stable') {
      r.titre = 'Température stable';
      r.texte = 'Aucun dépassement prévu.';
    } else {
      r.titre = p.tendance === 'hausse' ? 'Température en hausse' : 'Température en baisse';
      r.texte = p.fiable ? 'Aucun dépassement prévu au rythme actuel.' : 'Tendance peu fiable (peu de mesures ou R² faible).';
    }
    return r;
  });

  led = computed(() => {
    const l = this.etat()?.led;
    if (!l || !l.etat) return { allumee: false, titre: 'État inconnu', detail: 'Aucune commande envoyée.' };
    const quand = l.le ? fmtHeure(l.le) : '';
    if (l.en_attente) {
      return { allumee: false, titre: `Commande ${l.etat} en attente`,
        detail: `Émise à ${quand}, transmise au pont MQTT du poste local.` };
    }
    if (!l.envoyee) {
      return { allumee: false, titre: 'Commande non transmise',
        detail: `Aucun broker joignable à ${quand}. Vérifier le service Mosquitto.` };
    }
    return {
      allumee: l.etat === 'ON',
      titre: l.etat === 'ON' ? 'Allumée' : 'Éteinte',
      detail: `${l.etat} · ${quand} · ${l.source}${l.relayee ? ' (via le pont)' : ''}` +
        (l.brokers ? ` · ${l.brokers}` : '') + (l.confirmee ? ' · confirmé par la carte' : ' · en attente de confirmation'),
    };
  });

  resumeBrokers = computed(() => {
    const b = this.etat()?.brokers ?? [];
    return b.length ? `${b.filter((x) => x.connecte).length} / ${b.length} connecté(s)` : '';
  });
  resumeHumidite = computed(() => {
    const v = (this.etat()?.mesures ?? []).map((m) => m.hum).filter((h): h is number => h !== null);
    if (!v.length) return '';
    const moy = v.reduce((a, b) => a + b, 0) / v.length;
    return `min ${Math.round(Math.min(...v))} % · moy ${Math.round(moy)} % · max ${Math.round(Math.max(...v))} %`;
  });
  resumeIncidents = computed(() => {
    const j = this.jours();
    if (!j.length) return '';
    const total = j.reduce((a, x) => a + x.nb, 0), duree = j.reduce((a, x) => a + x.duree_min, 0);
    return `${total} sur ${j.length} jours · ${Math.round(duree)} min hors plage`;
  });

  activite(age: number | null) {
    return age === null ? '—' : age < 60 ? age + ' s' : Math.round(age / 60) + ' min';
  }

  /* ------------------------------------------------------------ cycle de vie */
  ngOnInit() {
    this.rafraichir();
    this.chargerIncidents();
    this.minuteries.push(
      setInterval(() => this.rafraichir(), PERIODE_MS),
      setInterval(() => this.chargerIncidents(), 60000),
      setInterval(() => this.maintenant.set(Date.now()), 1000),
    );
    window.addEventListener('resize', this.redessiner);
  }

  ngOnDestroy() {
    this.minuteries.forEach(clearInterval);
    window.removeEventListener('resize', this.redessiner);
    this.clientMqtt?.end(true);
  }

  private redessiner = () => {
    this.dessinerTemperature();
    this.dessinerHumidite();
    this.dessinerIncidents();
  };

  async rafraichir() {
    try {
      const e = await this.api.etat(Math.max(this.nGraphe(), 5));
      this.evenements(e);
      this.tempDirect.set(null);
      this.etat.set(e);
      this.maj.set(fmtHeure(new Date()));
      this.demarrerTempsReel(e.mqtt);
      this.dessinerTemperature();
      this.dessinerHumidite();
    } catch (err) {
      console.error('Erreur /api/etat/ :', err);
    }
  }

  async chargerIncidents() {
    try {
      this.jours.set((await this.api.incidentsParJour(14)).jours);
      this.dessinerIncidents();
    } catch (err) {
      console.error('Erreur /api/stats/incidents/ :', err);
    }
  }

  changerPeriode(n: number) {
    this.nGraphe.set(n);
    this.rafraichir();
  }

  /** Notifications a l'ecran quand l'etat change (ouverture, escalade, fin, capteur). */
  private evenements(e: Etat) {
    const inc = e.incident, id = inc ? inc.id : null, niveau = inc ? inc.niveau : 0;
    if (this.ancienIncident !== undefined) {
      if (id && id !== this.ancienIncident) {
        this.toasts.afficher(`Incident n°${id} ouvert : température hors plage.`, 'rouge', 9000);
      } else if (id && niveau > this.ancienNiveau) {
        this.toasts.afficher(`Incident n°${id} : passage au niveau ${NIVEAUX[niveau].toLowerCase()} (op${niveau} prévenu).`, 'rouge', 9000);
      } else if (!id && this.ancienIncident) {
        this.toasts.afficher(`Incident n°${this.ancienIncident} clôturé : retour dans la plage.`, 'vert', 9000);
      }
    }
    const ligne = e.capteur.en_ligne;
    if (this.enLigne !== null && ligne !== this.enLigne) {
      this.toasts.afficher(ligne ? 'Le capteur transmet de nouveau.' : 'Capteur hors ligne : aucune mesure reçue.', ligne ? 'vert' : 'orange');
    }
    const m = e.derniere;
    if (m && m.incident && this.dernierId !== null && m.id !== this.dernierId) this.bip();
    this.enLigne = ligne;
    this.ancienIncident = id;
    this.ancienNiveau = niveau;
    if (m) this.dernierId = m.id;
  }

  /* ------------------------------------------------------------ actions */
  async accuser(id: number) {
    this.envoi.set(true);
    try {
      await this.api.post(`/api/incidents/${id}/accuser/`);
      this.toasts.afficher(`Accusé de réception enregistré (incident n°${id}).`, 'vert');
    } catch (e) {
      this.toasts.afficher(messageErreur(e), 'orange');
    } finally {
      this.envoi.set(false);
      this.rafraichir();
    }
  }

  async commanderLed(cmd: 'ON' | 'OFF') {
    this.envoi.set(true);
    try {
      const r: any = await this.api.post('/api/led/', { etat: cmd });
      if (r?.status === 'en_attente') this.toasts.afficher(`Commande ${cmd} transmise au pont MQTT.`, 'orange');
      else this.toasts.afficher(`Commande ${cmd} publiée (${r.brokers}).`, 'vert');
    } catch (e) {
      this.toasts.afficher(messageErreur(e), 'orange', 8000);
    } finally {
      this.envoi.set(false);
      this.rafraichir();
    }
  }

  /* ------------------------------------------------------------ alarme sonore */
  basculerSon() {
    this.sonActif.update((v) => !v);
    if (this.sonActif()) {
      this.audio ??= new AudioContext();
      this.audio.resume();
      this.bip(1);
    }
  }

  private bip(n = 3) {
    if (!this.sonActif() || !this.audio) return;
    for (let i = 0; i < n; i++) {
      const osc = this.audio.createOscillator(), gain = this.audio.createGain();
      osc.type = 'sine';
      osc.frequency.value = 880;
      gain.gain.value = 0.15;
      osc.connect(gain).connect(this.audio.destination);
      const t = this.audio.currentTime + i * 0.35;
      osc.start(t);
      osc.stop(t + 0.18);
    }
  }

  /* ------------------------------------------------------------ temps reel MQTT (WebSocket) */
  private demarrerTempsReel(mqtt: any) {
    if (this.clientMqtt !== null || !mqtt?.websocket) return;
    this.clientMqtt = false; // chargement en cours
    const s = document.createElement('script');
    s.src = 'https://unpkg.com/mqtt@4.3.7/dist/mqtt.min.js';
    s.onload = () => {
      const p = mqtt.prefixe_public ? mqtt.prefixe_public + '/' : '';
      const client = (window as any).mqtt.connect(mqtt.websocket, {
        clientId: 'angular-' + Math.random().toString(16).slice(2, 10),
      });
      this.clientMqtt = client;
      client.on('connect', () => {
        this.tempsReel.set(true);
        client.subscribe([p + 'coldchain/live/+', p + 'sensors/+/dht11', p + 'coldchain/+/mesure']);
      });
      client.on('close', () => this.tempsReel.set(false));
      client.on('message', (_topic: string, message: Uint8Array) => {
        try {
          const d = JSON.parse(new TextDecoder().decode(message));
          const t = d.temp ?? d.temperature;
          if (t === undefined || t === null) return;
          this.tempDirect.set(Number(t));
          setTimeout(() => this.rafraichir(), 800);
        } catch {
          /* message non JSON */
        }
      });
    };
    document.head.appendChild(s);
  }

  /* ------------------------------------------------------------ graphes (canvas) */
  private couleur(nom: string) {
    return getComputedStyle(document.documentElement).getPropertyValue(nom).trim();
  }

  private cadre(ref: ElementRef<HTMLCanvasElement>) {
    const c = ref.nativeElement, dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
    c.width = w * dpr;
    c.height = h * dpr;
    const g = c.getContext('2d')!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    g.font = '11px Inter, Segoe UI, system-ui, sans-serif';
    g.fillStyle = this.couleur('--text-3');
    return { g, w, h };
  }

  private axeTemps(g: CanvasRenderingContext2D, pts: Mesure[], gauche: number, droite: number, w: number, h: number) {
    g.fillStyle = this.couleur('--text-3');
    g.fillText(fmtHeure(pts[0].dt), gauche, h - 6);
    const fin = fmtHeure(pts[pts.length - 1].dt);
    g.fillText(fin, w - droite - g.measureText(fin).width, h - 6);
  }

  dessinerTemperature() {
    const e = this.etat();
    if (!e) return;
    const { g, w, h } = this.cadre(this.canvasTemp());
    const plage = [e.config.temp_min, e.config.temp_max];
    const pts = e.mesures.filter((m) => m.temp !== null);
    const gauche = 38, droite = 10, haut = 10, bas = 24;
    if (pts.length < 2) {
      g.fillText('Pas encore assez de mesures.', gauche, h / 2);
      this.points = [];
      return;
    }
    const temps = pts.map((m) => m.temp as number);
    const ymin = Math.floor(Math.min(plage[0], ...temps) - 1), ymax = Math.ceil(Math.max(plage[1], ...temps) + 1);
    const X = (i: number) => gauche + ((w - gauche - droite) * i) / (pts.length - 1);
    const Y = (v: number) => haut + (h - haut - bas) * (1 - (v - ymin) / (ymax - ymin));
    g.strokeStyle = this.couleur('--border');
    g.lineWidth = 1;
    const pas = Math.max(1, Math.round((ymax - ymin) / 5));
    for (let v = ymin; v <= ymax; v += pas) {
      g.beginPath(); g.moveTo(gauche, Y(v)); g.lineTo(w - droite, Y(v)); g.stroke();
      g.fillText(v + ' °C', 0, Y(v) + 4);
    }
    g.fillStyle = this.couleur('--ok-soft');
    g.fillRect(gauche, Y(plage[1]), w - gauche - droite, Y(plage[0]) - Y(plage[1]));
    g.strokeStyle = this.couleur('--ok');
    g.setLineDash([4, 4]);
    plage.forEach((v) => { g.beginPath(); g.moveTo(gauche, Y(v)); g.lineTo(w - droite, Y(v)); g.stroke(); });
    g.setLineDash([]);
    g.strokeStyle = this.couleur('--accent');
    g.lineWidth = 2;
    g.lineJoin = 'round';
    g.beginPath();
    pts.forEach((m, i) => (i ? g.lineTo(X(i), Y(m.temp!)) : g.moveTo(X(i), Y(m.temp!))));
    g.stroke();
    g.fillStyle = this.couleur('--crit');
    pts.forEach((m, i) => {
      if (m.incident || m.temp! < plage[0] || m.temp! > plage[1]) {
        g.beginPath(); g.arc(X(i), Y(m.temp!), 3, 0, 7); g.fill();
      }
    });
    this.points = pts.map((m, i) => ({ x: X(i), m }));
    this.yTemp = Y;
    this.axeTemps(g, pts, gauche, droite, w, h);
  }
  private yTemp: (v: number) => number = () => 0;

  survol(ev: MouseEvent) {
    if (!this.points.length) return;
    const x = ev.clientX - (ev.target as HTMLElement).getBoundingClientRect().left;
    const p = this.points.reduce((a, b) => (Math.abs(b.x - x) < Math.abs(a.x - x) ? b : a));
    this.bulle.set({ x: p.x, y: this.yTemp(p.m.temp!), m: p.m });
  }

  dessinerHumidite() {
    const e = this.etat();
    if (!e) return;
    const { g, w, h } = this.cadre(this.canvasHum());
    const pts = e.mesures.filter((m) => m.hum !== null);
    const gauche = 34, droite = 8, haut = 10, bas = 22;
    if (pts.length < 2) {
      g.fillText('Pas encore assez de mesures.', gauche, h / 2);
      return;
    }
    const vals = pts.map((m) => m.hum as number);
    const ymin = Math.max(0, Math.floor((Math.min(...vals) - 5) / 10) * 10);
    const ymax = Math.min(100, Math.ceil((Math.max(...vals) + 5) / 10) * 10);
    const X = (i: number) => gauche + ((w - gauche - droite) * i) / (pts.length - 1);
    const Y = (v: number) => haut + (h - haut - bas) * (1 - (v - ymin) / Math.max(1, ymax - ymin));
    g.strokeStyle = this.couleur('--border');
    g.lineWidth = 1;
    for (let v = ymin; v <= ymax; v += 10) {
      g.beginPath(); g.moveTo(gauche, Y(v)); g.lineTo(w - droite, Y(v)); g.stroke();
      g.fillText(v + ' %', 0, Y(v) + 4);
    }
    g.strokeStyle = this.couleur('--hum');
    g.lineWidth = 2;
    g.lineJoin = 'round';
    g.beginPath();
    vals.forEach((v, i) => (i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v))));
    g.stroke();
    this.axeTemps(g, pts, gauche, droite, w, h);
  }

  dessinerIncidents() {
    const jours = this.jours();
    const { g, w, h } = this.cadre(this.canvasInc());
    if (!jours.length) {
      g.fillText('Chargement…', 30, h / 2);
      return;
    }
    const gauche = 26, droite = 6, haut = 10, bas = 22;
    const max = Math.max(2, ...jours.map((j) => j.nb));
    const pas = (w - gauche - droite) / jours.length, largeur = Math.max(6, pas * 0.56);
    const Y = (v: number) => haut + (h - haut - bas) * (1 - v / max);
    g.strokeStyle = this.couleur('--border');
    for (let v = 0; v <= max; v += Math.max(1, Math.round(max / 4))) {
      g.beginPath(); g.moveTo(gauche, Y(v)); g.lineTo(w - droite, Y(v)); g.stroke();
      g.fillText(String(v), 4, Y(v) + 4);
    }
    const teintes: Record<number, string> = {
      0: this.couleur('--text-3'), 1: this.couleur('--warn'), 2: this.couleur('--sev'), 3: this.couleur('--crit'),
    };
    this.barres = [];
    jours.forEach((j, i) => {
      const x = gauche + i * pas + (pas - largeur) / 2;
      if (j.nb) {
        g.fillStyle = teintes[j.niveau_max] || teintes[1];
        g.fillRect(x, Y(j.nb), largeur, Y(0) - Y(j.nb));
      }
      this.barres.push({ x, largeur, j });
      if (i % 2 === 0 || jours.length <= 7) {
        const txt = new Date(j.date + 'T12:00:00').toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' });
        g.fillStyle = this.couleur('--text-3');
        g.fillText(txt, x + largeur / 2 - g.measureText(txt).width / 2, h - 6);
      }
    });
  }

  survolBarres(ev: MouseEvent) {
    const cible = ev.target as HTMLElement;
    const x = ev.clientX - cible.getBoundingClientRect().left;
    const b = this.barres.find((b) => x >= b.x - 4 && x <= b.x + b.largeur + 4);
    cible.title = b
      ? `${new Date(b.j.date + 'T12:00:00').toLocaleDateString('fr-FR')} : ${b.j.nb} incident(s), ${Math.round(b.j.duree_min)} min hors plage`
      : '';
  }
}
