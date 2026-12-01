import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';

/* ------------------------------------------------------------------ types */
export interface Utilisateur {
  connecte: boolean;
  nom: string | null;
  admin: boolean;
  peut_agir: boolean;
  niveau_operateur: number | null;
}

export interface Mesure {
  id: number;
  temp: number | null;
  hum: number | null;
  dt: string;
  incident: boolean;
  compteur: number;
  op1: boolean;
  op2: boolean;
  op3: boolean;
}

export interface IncidentResume {
  id: number;
  debut: string;
  fin: string | null;
  duree: string;
  niveau: number;
  libelle_niveau: string;
  nb_mesures: number;
  temp_min_obs: number | null;
  temp_max_obs: number | null;
  accuse: boolean;
  accuse_par: string | null;
  accuse_le: string | null;
}

export interface Stats {
  nb_mesures: number;
  temp_min: number | null;
  temp_max: number | null;
  temp_moy: number | null;
  conformite_pct: number | null;
  nb_incidents: number;
  mkt: number | null;
}

export interface Operateurs {
  niveau: number;
  libelle: string;
  noms: string[];
  sollicite: boolean;
  prevenu_le: string | null;
}

export interface Etat {
  config: {
    temp_min: number;
    temp_max: number;
    seuil_op1: number;
    seuil_op2: number;
    seuil_op3: number;
    hors_ligne_apres_s: number;
  };
  capteur: { en_ligne: boolean; derniere_mesure_il_y_a_s: number | null };
  derniere: Mesure | null;
  mesures: Mesure[];
  incident: IncidentResume | null;
  dernier_incident_clos: IncidentResume | null;
  stats_24h: Stats;
  led: any;
  brokers: any[];
  prevision: any;
  jumeau: any;
  mqtt: any;
  utilisateur: Utilisateur & { peut_agir_incident: boolean };
  operateurs: Operateurs[];
}

export interface LigneJournal {
  id: number;
  debut: string;
  fin: string | null;
  en_cours: boolean;
  duree: string;
  niveau: number;
  nb_mesures: number;
  temp_min_obs: number | null;
  temp_max_obs: number | null;
  accuse_par: string | null;
  accuse_le: string | null;
  nb_commentaires: number;
}

export interface Journal {
  incidents: LigneJournal[];
  nb_archives: number;
  nb_a_archiver: number;
  stats_7j: Stats;
  config: { temp_min: number; temp_max: number };
  utilisateur: Utilisateur;
}

export interface Commentaire {
  id: number;
  texte: string;
  cree_le: string;
  modifie_le: string | null;
  auteur: string;
  niveau: number | null;
  admin: boolean;
  modifiable: boolean;
}

export interface PageIncident extends LigneJournal {
  libelle_niveau: string;
  compteur_max: number;
  archive: boolean;
  archive_le: string | null;
  archive_par: string | null;
  delai_prise_en_charge: string;
  commentaires: Commentaire[];
  notifications: any[];
  mesures: Mesure[];
  chronologie: { quand: string; icone: string; couleur: string; titre: string; texte: string }[];
  operateurs: Operateurs[];
  config: { temp_min: number; temp_max: number; seuils: number[] };
  utilisateur: Utilisateur;
  peut_agir_incident: boolean;
  raison_refus: string;
}

/** Message d'erreur lisible a partir d'une reponse Django REST. */
export function messageErreur(e: unknown): string {
  if (e instanceof HttpErrorResponse) {
    return e.error?.erreur || e.error?.detail || `Erreur ${e.status}`;
  }
  return String(e);
}

/* ------------------------------------------------------------------ API */
@Injectable({ providedIn: 'root' })
export class Api {
  private http = inject(HttpClient);

  get<T>(url: string): Promise<T> {
    return firstValueFrom(this.http.get<T>(url));
  }
  post<T>(url: string, corps: unknown = {}): Promise<T> {
    return firstValueFrom(this.http.post<T>(url, corps));
  }
  patch<T>(url: string, corps: unknown): Promise<T> {
    return firstValueFrom(this.http.patch<T>(url, corps));
  }
  delete(url: string): Promise<unknown> {
    return firstValueFrom(this.http.delete(url));
  }

  etat(n: number) {
    return this.get<Etat>(`/api/etat/?n=${n}`);
  }
  incidentsParJour(jours = 14) {
    return this.get<{ jours: { date: string; nb: number; duree_min: number; niveau_max: number }[] }>(
      `/api/stats/incidents/?jours=${jours}`,
    );
  }
  journal(archives: boolean, statut: string) {
    return this.get<Journal>(`/api/journal/?archives=${archives ? 1 : 0}&statut=${statut}`);
  }
  incident(id: number) {
    return this.get<PageIncident>(`/api/incidents/${id}/page/`);
  }
}

/* ------------------------------------------------------------------ session */
@Injectable({ providedIn: 'root' })
export class Auth {
  private api = inject(Api);
  readonly utilisateur = signal<Utilisateur | null>(null);

  async charger() {
    try {
      this.utilisateur.set(await this.api.get<Utilisateur>('/api/auth/moi/'));
    } catch {
      this.utilisateur.set(null);
    }
  }
  async connexion(username: string, password: string) {
    this.utilisateur.set(await this.api.post<Utilisateur>('/api/auth/connexion/', { username, password }));
  }
  async deconnexion() {
    this.utilisateur.set(await this.api.post<Utilisateur>('/api/auth/deconnexion/'));
    await this.charger(); // nouveau cookie CSRF apres la deconnexion
  }
}

/* ------------------------------------------------------------------ notifications */
export interface Toast {
  id: number;
  texte: string;
  type: 'vert' | 'orange' | 'rouge' | '';
}

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly liste = signal<Toast[]>([]);
  private n = 0;

  afficher(texte: string, type: Toast['type'] = '', duree = 5000) {
    const id = ++this.n;
    this.liste.update((l) => [...l, { id, texte, type }]);
    setTimeout(() => this.liste.update((l) => l.filter((t) => t.id !== id)), duree);
  }
}

/* ------------------------------------------------------------------ format */
const TZ = { timeZone: 'Africa/Casablanca' };
export const fmtHeure = (d: string | Date) => new Date(d).toLocaleTimeString('fr-FR', TZ);
export const fmtDate = (d: string | Date) => new Date(d).toLocaleDateString('fr-FR', TZ);
export const fmtDateHeure = (d: string | Date | null) =>
  d ? `${fmtDate(d)} ${fmtHeure(d)}` : '—';
export const nombre = (v: number, dec = 1) =>
  Number(v).toLocaleString('fr-FR', { minimumFractionDigits: dec, maximumFractionDigits: dec });
export const fmt = (v: number | null | undefined, unite = '', dec = 1) =>
  v === null || v === undefined ? '--' : nombre(v, dec) + unite;
export const NIVEAUX: Record<number, string> = { 1: 'Alerte', 2: 'Sévère', 3: 'Critique' };
export const BADGE_NIVEAU: Record<number, string> = { 1: 'b-orange', 2: 'b-sev', 3: 'b-rouge' };
