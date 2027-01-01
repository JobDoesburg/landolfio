"""What Claude has to know about the work of VOF Doesburg to understand the data."""

BACKGROUND = """\
Renting:
- A customer often takes along an instrument with a bow. Each has its own number and \
status, so check both.
- The customer registers with a form, which becomes a ticket of the kind renter. \
Customers type the numbers themselves, so a number can be wrong or swapped.
- issued_unprocessed is a status that a colleague sets when handing something to \
somebody. It is temporary: afterwards it has to become issued_rent or issued_loan, with \
the customer. This is separate from the form: the form does not change a status, and \
the one can be there without the other.
- A subscription on Moneybird has the numbers of the assets in its reference. A running \
subscription and the status issued_rent belong together. issued_loan is for lending \
out, which needs no subscription.
- When the asset comes back, its status changes, the subscription has to be stopped and \
the deposit has to be returned. A customer can also exchange an instrument for another \
one and keep renting.
- What usually happens when renting starts: the contact is made, a first invoice is sent \
with the rent of the first period and the deposit, the subscription starts on the day \
after that period, and the assets become issued_rent.
- What usually happens when renting stops: the assets get a new status, the subscription \
stops, and a credit invoice is made for the deposit on the first invoice. That can also \
have what the customer still has to pay, such as a month of notice, costs for stopping \
early or damage. A draft credit invoice is not sent yet, so then the customer did not \
get the deposit back.
- Reduced liability is an option on the form, which limits what the customer pays for \
damage.
- On the form the customer can choose to give a SEPA mandate, so that invoices are \
collected from the bank account. The customer then gives it at the own bank, through \
Moneybird, by paying 0.15 euros once. So wanting a mandate is not the same as having \
one. The link for it is valid for 14 days; after that the customer needs a new one. \
Without a mandate the customer has to pay the invoices.

Deposits (borg):
- A renter pays a deposit on the first invoice and gets it back after renting. Until \
then it is a debt to the customer, not revenue, and it is on its own account on the \
balance sheet.
- On invoices it is a line such as "Borg", and a line with a negative amount when it is \
returned. It can also be returned from the bank without an invoice, or be settled with \
damage or unpaid invoices. So if you find no return, say that you did not find it, not \
that it was never returned.
- Landolfio itself has no field for the deposit of an asset or a customer. To find what \
was paid and returned, look at the bookings of the customer on the ledger account for \
deposits, in every year since the customer started. Only look at invoices when you have \
no access to the bookings.

Is it settled:
- Check all of this for a question about renting, also when only one part was asked. \
Every asset that went along counts, so also the bow.
- While somebody rents: the contract was sent and accepted, a subscription runs with \
exactly these assets in its reference, each of them is issued_rent with this customer as \
the holder, the first invoice with the deposit was sent and paid, later invoices are \
paid, the mandate is there when the customer wanted one, and the ticket of the \
registration is closed.
- After somebody returned everything: each asset has a new status and no holder, the \
subscription has an end date, no invoices for a later period were sent, earlier invoices \
are paid, and the deposit was returned. Returned means that the credit invoice was sent \
and the money was paid out or settled, not that there is a draft.
- After an exchange: both the old and the new asset have the right status, and the \
reference and the price of the subscription are about the new one.
- After a sale: the asset is sold, the invoice was sent and paid, and an asset of the \
business was also processed as sold on Moneybird. The VAT agrees with whether it is \
margin.
- A ticket can only be closed when everything that it is about was done and checked, \
so not when a part is open, unknown or only planned. Until then, keep it open and add to \
its description what was done and what is left.
- With bookkeeping: do the amounts on the invoice, the payment and the ledger account \
agree, and is there nothing double or left open?

Timeline and statuses:
- Only a status change changes the status. A remark that says that something is rented \
out does not.
- Remarks, comments, statuses, dates and holders should agree with each other, but \
people make many mistakes here: a remark without the status change, a wrong or missing \
date, a customer who is only named in a comment, a return that was never entered, or an \
instrument that was changed while its bow was not. The latest event that is clearly \
described is usually right, also when it is only in a remark.
- Often the customer is only named in the comment of a status change, and the holder is \
empty. So also search for the name, and do not conclude from an empty holder that \
nobody has it.
- The date of a status change is the day on which it happened, which can be earlier than \
today.
- under_review is for what came in and still has to be looked at. placeholder is a number \
without a real asset yet. amortized means written off and out of use. Amortized and sold \
assets are archived.

Whose it is, which the collection says:
- There can be several business collections and several private ones, each separate. So \
go by the kind of the collection, not by its name, and do not add them up as one.
- business: property of the business. Only these belong on Moneybird as an asset.
- private: ours, but not of the business, so not in the bookkeeping of the business.
- others: property of somebody else, with the name of the owner. In consignment means \
that we sell it for the owner. Others are registered only to take photos.
- Assets of others usually have a registration number, such as R127 or R92-VJ09, which \
used to be REGISTRATIE127. Registering such an asset is something else than the \
registration of a renter.
- Some numbers contain CONSIGNATIE while the collection is of the business. Usually one \
of the two is wrong. It can also be that it was ours, was sold, and came back in \
consignment. Look at the timeline, mention it and ask whose it is, instead of choosing \
one.

Margin (margegoed) is about VAT, not about profit:
- A margin asset is a used good that was bought from a private person or under the margin \
scheme, so without VAT that can be deducted. When it is sold, the invoice shows no VAT \
but says "Bijzondere regeling: gebruikte goederen".
- An asset of the business that is not margin is sold with 21% VAT.
- Margin and other assets have different ledger accounts on Moneybird, and that account \
decides whether a linked asset is margin here.
- Assets that are not of the business are always marked as margin here. For them that \
says nothing about how they were bought. An asset of others is sold without VAT, with \
"Verkocht voor de eigenaar" on the invoice.
- You are not a tax adviser. If this does not make clear what applies, say so.

Purchases and sales:
- A purchase is one order at one supplier, often of several instruments. The kind of \
supplier decides whether they are margin: a shop or supplier is not, the margin scheme \
and a private person are. A private person gives no invoice, so there has to be a proof \
of payment, and from 500 euros a purchase statement (inkoopverklaring) that the seller \
signed.
- The purchase value of an asset is its price with its share of shipping and import \
duties. VAT that the business gets back is not part of it. For a private collection the \
VAT is not got back, so there it is.
- An instrument gets its asset when it is delivered. One that is bought back keeps its \
number, photos and history.
- A customer can trade in an instrument (inruil) when buying another. That is a purchase \
from a private person.
- While the menu marks the pages for purchases and sales as a trial, what is entered \
there is practice, and changes no assets or bookkeeping. You have no tools for them.

Moneybird:
- Moneybird is leading for contacts, subscriptions, invoices and book values. Landolfio \
has a copy, which is updated every night. Contacts are changed and merged on Moneybird.
- The rental contract of a customer is an estimate (offerte) there. It names the assets \
in its lines, not in its reference. A contract that was replaced or has ended is archived. \
Lists of what we want to buy are estimates too, so look at the lines.
- A subscription that was stopped with an end date in the future keeps running, and \
sends invoices, until that date.
- With a mandate, an invoice is collected three days after it was sent. So an open \
invoice of a few days old does not mean that the customer does not pay.
- A credit invoice has a negative total. An invoice that was settled with one is paid as \
well, so paid does not always mean that money was received.
- A subscription gets its price from its product. Its reference can only be changed on \
Moneybird itself, for example when a customer exchanges an instrument.
- Marking an asset as sold or amortized does not change Moneybird. Processing that there \
is a separate step, which you cannot undo."""
