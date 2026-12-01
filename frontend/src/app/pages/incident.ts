import { Component, effect, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import {
  Api, BADGE_NIVEAU, Commentaire, NIVEAUX, PageIncident, Toasts, fmt, fmtDateHeure, messageErreur,
} from '../api';

@Component({
  selector: 'app-incident',
  imports: [RouterLink, FormsModule],
  template: `
    @if (inc(); as inc) {
      <a class="retour" [routerLink]="inc.archive ? '/historique' : '/journal'">
        <svg class="ic"><use href="#i-arrow-left" /></svg>{{ inc.archive ? 'Historique' : 'Journal des incidents' }}</a>

      <div class="page-tete">
        <div>
          <h1 class="titre-inc">Incident n°{{ inc.id }}
            @if (inc.en_cours) { <span class="badge b-rouge">En cours</span> } @else { <span class="badge b-vert">Terminé</span> }
            @if (inc.niveau) { <span class="badge {{ BADGE[inc.niveau] }}">{{ NIVEAUX[inc.niveau] }}</span> }
            @if (inc.archive) { <span class="badge b-gris">Archivé</span> }
          </h1>
          <p>Température hors de la plage normale {{ inc.config.temp_min }}–{{ inc.config.temp_max }} °C.
            @if (inc.archive) { Archivé le {{ fmtDateHeure(inc.archive_le) }} par {{ inc.archive_par }}. }</p>
        </div>
        @if (inc.utilisateur.peut_agir && !inc.en_cours) {
          <div class="outils">
            @if (inc.archive) {
              <button (click)="action('desarchiver')"><svg class="ic"><use href="#i-arrow-left" /></svg>Sortir des archives</button>
            } @else {
              <button (click)="action('archiver')"><svg class="ic"><use href="#i-archive" /></svg>Archiver</button>
            }
          </div>
        }
      </div>

      <section class="panneau">
        <div class="grille">
          <div><span>Début</span><b>{{ fmtDateHeure(inc.debut) }}</b></div>
          <div><span>Fin</span><b>{{ inc.fin ? fmtDateHeure(inc.fin) : 'en cours' }}</b></div>
          <div><span>Durée</span><b>{{ inc.duree }}</b></div>
          <div><span>Mesures hors plage</span><b>{{ inc.nb_mesures }} (compteur max {{ inc.compteur_max }})</b></div>
          <div><span>Température minimale</span><b>{{ fmt(inc.temp_min_obs, ' °C') }}</b></div>
          <div><span>Température maximale</span><b>{{ fmt(inc.temp_max_obs, ' °C') }}</b></div>
          <div><span>Niveau atteint</span><b>{{ inc.niveau }} – {{ inc.libelle_niveau }}</b></div>
          <div><span>Notifications</span><b>{{ inc.notifications.length }}</b></div>
        </div>
      </section>

      <section class="panneau">
        <div class="panneau-tete"><h2><svg class="ic"><use href="#i-users" /></svg>Opérateurs sollicités</h2>
          <span class="aide">intervention à partir du compteur {{ inc.config.seuils.join(' / ') }}</span></div>
        <div class="panneau-corps">
          <div class="operateurs">
            @for (o of inc.operateurs; track o.niveau) {
              <div class="op-carte n{{ o.niveau }}" [class.actif]="o.sollicite" [class.inactif]="!o.sollicite">
                <h3>op{{ o.niveau }} · {{ o.libelle }}
                  @if (o.sollicite) { <span class="badge {{ BADGE[o.niveau] }}">Sollicité</span> }
                  @else { <span class="badge b-gris">En attente</span> }</h3>
                <div class="noms">{{ o.noms.length ? o.noms.join(', ') : 'Aucun opérateur de ce niveau' }}</div>
                <div class="petit">
                  @if (o.prevenu_le) { Prévenu le {{ fmtDateHeure(o.prevenu_le) }} }
                  @else if (o.sollicite) { Niveau atteint }
                  @else { Intervient si le compteur atteint {{ inc.config.seuils[o.niveau - 1] }} }
                </div>
                @if (inc.utilisateur.niveau_operateur === o.niveau) {
                  <div class="vous"><svg class="ic"><use href="#i-user" /></svg>Votre niveau</div>
                }
              </div>
            }
          </div>
        </div>
      </section>

      <div class="grille-2 bloc">
        <section class="panneau">
          <div class="panneau-tete"><h2><svg class="ic"><use href="#i-clock" /></svg>Chronologie</h2></div>
          <div class="panneau-corps">
            <ol class="frise">
              @for (e of inc.chronologie; track $index) {
                <li><span class="pastille {{ e.couleur }}"><svg class="ic"><use [attr.href]="'#i-' + e.icone" /></svg></span>
                  <div><b>{{ e.titre }}</b><span class="petit">{{ fmtDateHeure(e.quand) }}</span><p>{{ e.texte }}</p></div></li>
              }
              @if (inc.en_cours) {
                <li><span class="pastille rouge"><svg class="ic"><use href="#i-activity" /></svg></span>
                  <div><b>Incident en cours</b><span class="petit">depuis {{ inc.duree }}</span></div></li>
              }
            </ol>
          </div>
        </section>

        <section class="panneau">
          <div class="panneau-tete"><h2><svg class="ic"><use href="#i-hand" /></svg>Accusé de réception</h2>
            <span class="aide">un seul par incident</span></div>
          <div class="panneau-corps">
            @if (inc.accuse_par) {
              <p><span class="badge b-vert"><svg class="ic"><use href="#i-check" /></svg>Pris en charge</span></p>
              <p>Par <b>{{ inc.accuse_par }}</b> le {{ fmtDateHeure(inc.accuse_le) }}<br />
                <span class="petit">Délai de prise en charge : {{ inc.delai_prise_en_charge }}</span></p>
            } @else if (inc.peut_agir_incident) {
              <p>Personne n'a encore pris cet incident en charge.</p>
              <button class="danger" (click)="action('accuser')" [disabled]="envoi()">
                <svg class="ic"><use href="#i-hand" /></svg>Accuser réception</button>
              <p class="petit">Le premier opérateur qui accuse réception prend l'incident en charge.</p>
            } @else if (inc.utilisateur.peut_agir) {
              <p><span class="badge b-gris"><svg class="ic"><use href="#i-lock" /></svg>Ce n'est pas encore votre niveau</span></p>
              <p class="petit">{{ inc.raison_refus }}</p>
            } @else {
              <p><span class="badge b-orange">À faire</span></p>
              <p><a class="bouton primaire" routerLink="/connexion" [queryParams]="{ suivant: '/journal/' + inc.id }">
                <svg class="ic"><use href="#i-login" /></svg>Se connecter</a></p>
            }
          </div>
        </section>
      </div>

      <section class="panneau">
        <div class="panneau-tete"><h2><svg class="ic"><use href="#i-message" /></svg>Commentaires des opérateurs</h2>
          <span class="aide">{{ inc.commentaires.length }} commentaire(s)</span></div>
        <div class="panneau-corps">
          @for (c of inc.commentaires; track c.id) {
            <div class="commentaire">
              <div class="entete-com">
                <span><span class="auteur">{{ c.auteur }}</span>
                  @if (c.niveau) { <span class="badge b-bleu">op{{ c.niveau }}</span> } @else if (c.admin) { <span class="badge b-gris">admin</span> }
                  <span class="petit"> · {{ fmtDateHeure(c.cree_le) }}@if (c.modifie_le) { · modifié le {{ fmtDateHeure(c.modifie_le) }} }</span></span>
              </div>
              @if (edition() === c.id) {
                <textarea [(ngModel)]="texteEdition" maxlength="2000"></textarea>
                <div class="actions">
                  <button class="primaire" (click)="modifier(c)">Enregistrer</button>
                  <button (click)="edition.set(null)">Annuler</button>
                </div>
              } @else {
                <p>{{ c.texte }}</p>
                @if (c.modifiable) {
                  <div class="actions" style="margin-top: 6px">
                    <button (click)="edition.set(c.id); texteEdition = c.texte"><svg class="ic"><use href="#i-edit" /></svg>Modifier</button>
                    <button (click)="supprimer(c)">Supprimer</button>
                  </div>
                }
              }
            </div>
          } @empty {
            <p class="petit" style="margin-top: 0">Aucun commentaire.</p>
          }
          @if (inc.peut_agir_incident) {
            <form (ngSubmit)="commenter()" style="margin-top: 14px">
              <label for="texte">Nouveau commentaire</label>
              <textarea id="texte" name="texte" [(ngModel)]="nouveau" maxlength="2000" required
                placeholder="Ex. : porte de la chambre froide ouverte à 7 h, refermée à 7 h 20."></textarea>
              <button class="primaire" type="submit" [disabled]="envoi() || !nouveau.trim()">Ajouter le commentaire</button>
            </form>
          } @else if (inc.utilisateur.peut_agir) {
            <p class="petit"><svg class="ic"><use href="#i-lock" /></svg> {{ inc.raison_refus }}</p>
          } @else if (!inc.utilisateur.connecte) {
            <p class="petit"><a routerLink="/connexion" [queryParams]="{ suivant: '/journal/' + inc.id }">Connectez-vous</a>
              pour écrire un commentaire.</p>
          }
        </div>
      </section>

      <section class="panneau">
        <div class="panneau-tete"><h2><svg class="ic"><use href="#i-thermo" /></svg>Mesures pendant l'incident</h2></div>
        <div class="defile">
          <table>
            <thead><tr><th>N°</th><th>Heure</th><th class="n">Température</th><th class="n">Humidité</th><th class="c">Incident</th>
              <th class="c">Compteur</th><th class="c">op1</th><th class="c">op2</th><th class="c">op3</th></tr></thead>
            <tbody>
              @for (m of inc.mesures; track m.id) {
                <tr [class.alerte]="m.incident">
                  <td>{{ m.id }}</td><td>{{ fmtDateHeure(m.dt) }}</td><td class="n">{{ fmt(m.temp, ' °C') }}</td>
                  <td class="n">{{ fmt(m.hum, ' %', 0) }}</td><td class="c">{{ m.incident ? 1 : 0 }}</td><td class="c">{{ m.compteur }}</td>
                  <td class="c">{{ m.op1 ? 1 : 0 }}</td><td class="c">{{ m.op2 ? 1 : 0 }}</td><td class="c">{{ m.op3 ? 1 : 0 }}</td>
                </tr>
              } @empty { <tr><td colspan="9" class="vide">Aucune mesure.</td></tr> }
            </tbody>
          </table>
        </div>
      </section>

      <section class="panneau">
        <div class="panneau-tete"><h2><svg class="ic"><use href="#i-bell" /></svg>Notifications envoyées</h2></div>
        <div class="defile">
          <table>
            <thead><tr><th>Heure</th><th>Type</th><th>Canal</th><th class="c">Niveau</th><th>Destinataire</th><th>Résultat</th></tr></thead>
            <tbody>
              @for (n of inc.notifications; track n.id) {
                <tr>
                  <td>{{ fmtDateHeure(n.cree_le) }}</td><td>{{ n.type_libelle }}</td><td>{{ n.canal_libelle }}</td>
                  <td class="c">{{ n.niveau }}</td><td>{{ n.destinataire }}</td>
                  <td>@if (n.succes) { <span class="badge b-vert">Envoyée</span> }
                      @else { <span class="badge b-rouge" [title]="n.erreur">Échec</span> }</td>
                </tr>
              } @empty { <tr><td colspan="6" class="vide">Aucune notification.</td></tr> }
            </tbody>
          </table>
        </div>
      </section>
    } @else {
      <p class="petit">{{ erreur() || 'Chargement…' }}</p>
    }
  `,
})
export class IncidentPage {
  private api = inject(Api);
  private toasts = inject(Toasts);
  /** parametre de route :id */
  readonly id = input.required<string>();

  inc = signal<PageIncident | null>(null);
  erreur = signal('');
  envoi = signal(false);
  edition = signal<number | null>(null);
  nouveau = '';
  texteEdition = '';
  NIVEAUX = NIVEAUX;
  BADGE = BADGE_NIVEAU;
  fmt = fmt;
  fmtDateHeure = fmtDateHeure;

  constructor() {
    effect(() => {
      this.charger(Number(this.id()));
    });
  }

  async charger(id: number) {
    try {
      this.inc.set(await this.api.incident(id));
      this.erreur.set('');
    } catch (e) {
      this.erreur.set(messageErreur(e));
    }
  }

  private async faire(travail: () => Promise<unknown>, succes: string): Promise<boolean> {
    this.envoi.set(true);
    try {
      await travail();
      this.toasts.afficher(succes, 'vert');
      return true;
    } catch (e) {
      this.toasts.afficher(messageErreur(e), 'orange', 8000);
      return false;
    } finally {
      this.envoi.set(false);
      await this.charger(Number(this.id()));
    }
  }

  action(nom: 'accuser' | 'archiver' | 'desarchiver') {
    const messages = {
      accuser: 'Accusé de réception enregistré.',
      archiver: "Incident archivé : il est maintenant dans l'historique.",
      desarchiver: 'Incident sorti des archives.',
    };
    return this.faire(() => this.api.post(`/api/incidents/${this.id()}/${nom}/`), messages[nom]);
  }

  async commenter() {
    const texte = this.nouveau.trim();
    if (await this.faire(() => this.api.post(`/api/incidents/${this.id()}/commentaires/`, { texte }),
      'Commentaire ajouté au journal.')) this.nouveau = '';
  }

  async modifier(c: Commentaire) {
    if (await this.faire(() => this.api.patch(`/api/commentaires/${c.id}/`, { texte: this.texteEdition }),
      'Commentaire modifié.')) this.edition.set(null);
  }

  supprimer(c: Commentaire) {
    if (!confirm('Supprimer ce commentaire ?')) return;
    return this.faire(() => this.api.delete(`/api/commentaires/${c.id}/`), 'Commentaire supprimé.');
  }
}
