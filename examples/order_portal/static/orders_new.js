// Optional enhancement: the form works without JavaScript (it posts to orders.new.page).
import { rhc, RhcError } from "/static/rhc.js";

const form = document.getElementById("order-form");
const errorBox = document.getElementById("order-error");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(form));
  delete body.csrf_token;
  body.quantity = Number(body.quantity);
  try {
    const result = await rhc.call("orders.create", body);
    window.location = form.dataset.viewUrl + "?order_id=" + encodeURIComponent(result.order_id);
  } catch (error) {
    if (error instanceof RhcError) {
      errorBox.textContent = error.details.length
        ? error.details.map((d) => `${d.field}: ${d.message}`).join("; ")
        : error.message;
      errorBox.hidden = false;
    } else {
      throw error;
    }
  }
});
