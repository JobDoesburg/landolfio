"""What Claude has to know about the work of VOF Doesburg to understand the data."""

BACKGROUND = """\
Renting:
- A customer often takes along an instrument with a bow. Each has its own number and \
status, so check both.
- The customer registers with a form, which becomes a ticket of the kind renter. \
Customers type the numbers themselves, so a number can be wrong or swapped. Until a \
colleague processes it, the status is issued_unprocessed. Then it becomes issued_rent, \
with the customer.
- A subscription on Moneybird has the numbers of the assets in its reference. A running \
subscription and the status issued_rent belong together. issued_loan is for lending \
out, which needs no subscription.
- When the asset comes back, its status changes, the subscription has to be stopped and \
the deposit has to be returned. A customer can also exchange an instrument for another \
one and keep renting.
- Reduced liability is an option on the form, which limits what the customer pays for \
damage.
- A mandate lets invoices be collected from the bank account of the customer. Without \
one the customer has to pay them.

Deposits (borg):
- A renter pays a deposit on the first invoice and gets it back after renting. Until \
then it is a debt to the customer, not revenue, and it is on its own account on the \
balance sheet.
- On invoices it is a line such as "Borg", and a line with a negative amount when it is \
returned. It can also be returned from the bank without an invoice, or be settled with \
damage or unpaid invoices. So if you find no return, say that you did not find it, not \
that it was never returned.
- Landolfio itself has no field for the deposit of an asset or a customer.

Timeline and statuses:
- Only a status change changes the status. A remark that says that something is rented \
out does not, so the two can contradict each other.
- Often the customer is only named in the comment of a status change, and the holder is \
empty. So also search for the name, and do not conclude from an empty holder that \
nobody has it.
- The date of a status change is the day on which it happened, which can be earlier than \
today.
- under_review is for what came in and still has to be looked at. placeholder is a number \
without a real asset yet. amortized means written off and out of use. Amortized and sold \
assets are archived.

Whose it is, which the collection says:
- business: property of the business. Only these belong on Moneybird as an asset.
- private: ours, but not of the business, so not in the bookkeeping of the business.
- others: property of somebody else, with the name of the owner. In consignment means \
that we sell it for the owner. Others are registered only to take photos.
- Assets of others usually have a registration number, such as R127 or R92-VJ09, which \
used to be REGISTRATIE127. Registering such an asset is something else than the \
registration of a renter.
- Some numbers contain CONSIGNATIE while the collection is of the business. Mention that \
and ask whose it is, instead of choosing one.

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
- Marking an asset as sold or amortized does not change Moneybird. Processing that there \
is a separate step, which you cannot undo."""
