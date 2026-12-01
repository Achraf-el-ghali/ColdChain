import { Component, effect, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { Api, BADGE_NIVEAU, Journal as DonneesJournal, NIVEAUX, Toasts, fmt, fmtDateHeure, messageErreur } from '../api';

@Component({
  selector: 'app-journal',
  imports: [RouterLink],
  template: `
    <div class="page-tete">
      <div>
        <h1>{{ archives() ? 'Historique des incidents' : 'Journal des incidents' }}</h1>
        <p>Un incident regroupe les mesures consécutives hors de la plage
          {{ d()?.config?.temp_min }}–{{ d()?.config?.temp_max }} °C.</p>
      </div>
      <div class="outils">
        @if (!archives() && d()?.utilisateur?.peut_agir && d()?.nb_a_archiver) {
          <button (click)="archiverTermines()"><svg class="ic"><use href="#i-archive" /></svg>
            Archiver les {{ d()?.nb_a_archiver }} incident(s) terminé(s)</button>
        }
        @if (d()?.utilisateur?.connecte) {
          <a class="bouton" href="/export/incidents.csv"><svg class="ic"><use href="#i-download" /></svg>Exporter le journal</a>
          <a class="bouton" href="/export/mesures.csv"><svg class="ic"><use href="#i-download" /></svg>Exporter les mesures</a>
        }
      </div>
    </div>

    <div class="resume">
      <div><span>Incidents (7 jours)</span><b>{{ d()?.stats_7j?.nb_incidents ?? '--' }}</b></div>
      <div><span>Mesures conformes (7 jours)</span><b>{{ fmt(d()?.stats_7j?.conformite_pct, ' %') }}</b></div>
      <div><span>Température minimale</span><b>{{ fmt(d()?.stats_7j?.temp_min, ' °C') }}</b></div>
      <div><span>Température maximale</span><b>{{ fmt(d()?.stats_7j?.temp_max, ' °C') }}</b></div>
    </div>

    <nav class="onglets">
      <a routerLink="/journal" [class.actif]="!archives()"><svg class="ic"><use href="#i-list" /></svg>Journal</a>
      <a routerLink="/historique" [class.actif]="archives()"><svg class="ic"><use href="#i-archive" /></svg>Historique
        <span class="compte">{{ d()?.nb_archives ?? 0 }}</span></a>
    </nav>

    <section class="panneau">
      <div class="panneau-tete barre-outils">
        <h2>Incidents</h2>
        <div class="segment">
          @for (f of filtres; track f.cle) {
            <a [routerLink]="[]" [queryParams]="{ statut: f.cle || null }" [class.actif]="(statut() || '') === f.cle">{{ f.libelle }}</a>
          }
        </div>
      </div>
      <div class="defile">
        <table>
          <thead>
            <tr><th>N°</th><th>Début</th><th>Fin</th><th>Durée</th><th>Niveau</th><th class="n">Mesures</th>
              <th class="n">T° min – max</th><th>Accusé de réception</th><th class="c">Commentaires</th><th></th></tr>
          </thead>
          <tbody>
            @for (inc of d()?.incidents; track inc.id) {
              <tr [class.en-cours]="inc.en_cours">
                <td>{{ inc.id }}</td>
                <td>{{ fmtDateHeure(inc.debut) }}</td>
                <td>@if (inc.fin) { {{ fmtDateHeure(inc.fin) }} } @else { <span class="badge b-rouge">En cours</span> }</td>
                <td>{{ inc.duree }}</td>
                <td>@if (inc.niveau) { <span class="badge {{ BADGE[inc.niveau] }}">{{ NIVEAUX[inc.niveau] }}</span> }
                    @else { <span class="badge b-gris">—</span> }</td>
                <td class="n">{{ inc.nb_mesures }}</td>
                <td class="n">{{ fmt(inc.temp_min_obs) }} – {{ fmt(inc.temp_max_obs, ' °C') }}</td>
                <td>@if (inc.accuse_par) { {{ inc.accuse_par }} <span class="petit">· {{ fmtDateHeure(inc.accuse_le) }}</span> }
                    @else { <span class="badge b-orange">À faire</span> }</td>
                <td class="c">{{ inc.nb_commentaires }}</td>
                <td><a class="bouton" [routerLink]="['/journal', inc.id]">Ouvrir</a></td>
              </tr>
            } @empty {
              <tr><td colspan="10" class="vide">
                @if (!d()) { Chargement… }
                @else if (archives()) { Aucun incident archivé. }
                @else { Aucun incident enregistré : la chaîne du froid est respectée. }
              </td></tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
})
export class Journal {
  private api = inject(Api);
  private toasts = inject(Toasts);
  /** route "historique" : data { archives: true } */
  readonly archives = input(false);
  /** ?statut=ouverts | clos | non_accuses */
  readonly statut = input<string | undefined>('');

  d = signal<DonneesJournal | null>(null);
  filtres = [
    { cle: '', libelle: 'Tous' },
    { cle: 'ouverts', libelle: 'En cours' },
    { cle: 'clos', libelle: 'Terminés' },
    { cle: 'non_accuses', libelle: 'Sans accusé' },
  ];
  NIVEAUX = NIVEAUX;
  BADGE = BADGE_NIVEAU;
  fmt = fmt;
  fmtDateHeure = fmtDateHeure;

  constructor() {
    effect(() => {
      this.charger(this.archives(), this.statut() || '');
    });
  }

  async charger(archives: boolean, statut: string) {
    this.d.set(await this.api.journal(archives, statut));
  }

  async archiverTermines() {
    try {
      const r = await this.api.post<{ archives: number }>('/api/journal/archiver-termines/');
      this.toasts.afficher(`${r.archives} incident(s) archivé(s).`, 'vert');
      this.charger(this.archives(), this.statut() || '');
    } catch (e) {
      this.toasts.afficher(messageErreur(e), 'orange');
    }
  }
}
