/** Keep the review session scoped to this page. */
import { mount } from "svelte";
import App from "./App.svelte";
import "./review.css";

mount(App, { target: document.getElementById("app") ?? document.body });
