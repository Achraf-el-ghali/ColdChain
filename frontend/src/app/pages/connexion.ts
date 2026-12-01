import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { Auth, Toasts, messageErreur } from '../api';

@Component({
  selector: 'app-connexion',
  imports: [FormsModule],
  template: `
    <section class="panneau" style="max-width: 400px; margin: 48px auto">
      <div class="panneau-corps" style="padding: 28px">
        <h1 style="font-size: 20px">Connexion</h1>
        <p class="sous-titre">Espace réservé aux opérateurs et à l'administrateur.</p>
        @if (erreur()) {
          <ul class="messages"><li class="error">{{ erreur() }}</li></ul>
        }
        <form (ngSubmit)="envoyer()">
          <p>
            <label for="username">Nom d'utilisateur</label>
            <input id="username" name="username" [(ngModel)]="username" autocomplete="username" required />
          </p>
          <p>
            <label for="password">Mot de passe</label>
            <input id="password" name="password" type="password" [(ngModel)]="password"
                   autocomplete="current-password" required />
          </p>
          <button class="primaire" type="submit" [disabled]="envoi()"
                  style="width: 100%; justify-content: center; margin-top: 6px">Se connecter</button>
        </form>
      </div>
    </section>
  `,
})
export class Connexion {
  private auth = inject(Auth);
  private router = inject(Router);
  private toasts = inject(Toasts);
  /** Page a rouvrir apres la connexion (?suivant=/journal/3) */
  readonly suivant = input<string>('');

  username = '';
  password = '';
  erreur = signal('');
  envoi = signal(false);

  async envoyer() {
    this.envoi.set(true);
    this.erreur.set('');
    try {
      await this.auth.connexion(this.username, this.password);
      this.toasts.afficher(`Bienvenue, ${this.auth.utilisateur()?.nom}.`, 'vert');
      this.router.navigateByUrl(this.suivant() || '/journal');
    } catch (e) {
      this.erreur.set(messageErreur(e));
    } finally {
      this.envoi.set(false);
    }
  }
}
