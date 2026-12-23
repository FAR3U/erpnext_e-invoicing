# Choisir sa plateforme agréée et remplir la page

Ce guide accompagne la page **Approved Platform** de l'application `e_invoicing` dans ERPNext.

## À quoi sert une plateforme agréée ?

Entre entreprises françaises, une facture électronique ne s'envoie pas par e-mail : elle passe par une
**plateforme agréée** par l'administration (PA, auparavant « PDP »). La plateforme transmet la facture à celle du
client et envoie les données demandées à l'administration.

| Date | Obligation |
| --- | --- |
| 1er septembre 2026 | Toutes les entreprises doivent pouvoir **recevoir** des factures électroniques. Les grandes entreprises et les ETI doivent aussi en émettre. |
| 1er septembre 2027 | Les PME, TPE et micro-entreprises doivent aussi en **émettre**. |

Informations officielles, à consulter car elles peuvent changer :

- [Liste des plateformes agréées](https://www.impots.gouv.fr/je-consulte-la-liste-des-plateformes-agreees)
- [Facturation électronique et plateformes agréées](https://www.impots.gouv.fr/facturation-electronique-et-plateformes-agreees)

## Choisir

Vérifiez que la plateforme est dans la liste officielle, puis demandez-lui :

1. Accepte-t-elle les fichiers **Factur-X** (profil EN 16931) déposés à la main ?
2. Gère-t-elle la **réception** des factures de vos fournisseurs ?
3. Quel est le prix, et combien de factures sont comprises ?
4. Combien de temps conserve-t-elle les factures, et comment les récupérer si vous partez ?
5. A-t-elle une API et un compte de test, si vous voulez automatiser plus tard ?
6. Votre expert-comptable travaille-t-il déjà avec elle ?

## Remplir la page

Dans ERPNext, cherchez **Approved Platform**. Seuls les administrateurs (System Manager) y ont accès.

| Champ | Quoi mettre |
| --- | --- |
| Nom de la plateforme | Son nom commercial |
| Numéro d'immatriculation | Le numéro de la liste officielle |
| Adresse du site | La page où vous vous connectez, en `https://` |
| Identifiant du compte | Votre numéro de client ou votre adresse de connexion, **jamais votre mot de passe** |
| Assistance | Téléphone ou e-mail |
| Accès technique (API) | Facultatif, voir plus bas |

## Envoyer une facture

1. Validez la facture dans ERPNext. Le fichier `<numéro>_Factur-X.pdf` s'ajoute aux pièces jointes.
2. Téléchargez ce fichier. N'utilisez pas le bouton d'impression : son PDF ne contient pas les données Factur-X.
3. Cliquez sur **Ouvrir** suivi du nom de votre plateforme, puis déposez le fichier.
4. Vérifiez sur la plateforme que la facture est acceptée. Son statut n'est pas affiché dans ERPNext.

**Une fois la facture déposée, ne l'annulez pas dans ERPNext** : corrigez-la par un avoir, à déposer lui aussi.
L'application ne peut pas savoir qu'une facture a été déposée, donc elle ne bloque pas l'annulation.

Si le client a donné une adresse de facturation électronique différente de son SIREN, indiquez-la sur sa fiche.

## Accès technique (API)

L'application **n'envoie rien elle-même**. Ces champs gardent au même endroit ce qu'un connecteur demanderait :
environnement, adresse de l'API, identifiant et clé. Laissez-les vides si vous n'en avez pas l'usage. La clé est
enregistrée chiffrée.

Un développeur peut les lire dans son application :

```python
platform = frappe.get_doc("Approved Platform")
secret = platform.get_password("api_secret", raise_exception=False)
```
