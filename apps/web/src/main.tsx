import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { ToastHost } from "./ui";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <ToastHost>
        <AuthProvider>
          <App />
        </AuthProvider>
      </ToastHost>
    </BrowserRouter>
  </StrictMode>,
);
