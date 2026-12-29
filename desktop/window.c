#include <webkit2/webkit2.h>

static const char *home;

static gboolean navigate(WebKitWebView *view, WebKitPolicyDecision *decision,
                         WebKitPolicyDecisionType type, gpointer unused) {
    if (type != WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION &&
        type != WEBKIT_POLICY_DECISION_TYPE_NEW_WINDOW_ACTION) return FALSE;
    WebKitNavigationAction *action = webkit_navigation_policy_decision_get_navigation_action(
        WEBKIT_NAVIGATION_POLICY_DECISION(decision));
    const char *uri = webkit_uri_request_get_uri(webkit_navigation_action_get_request(action));
    if (g_str_has_prefix(uri, home)) return FALSE;
    if (webkit_navigation_action_is_user_gesture(action) &&
        (g_str_has_prefix(uri, "https://") || g_str_has_prefix(uri, "http://")))
        gtk_show_uri_on_window(GTK_WINDOW(gtk_widget_get_toplevel(GTK_WIDGET(view))),
                               uri, GDK_CURRENT_TIME, NULL);
    webkit_policy_decision_ignore(decision);
    return TRUE;
}

static void activate(GtkApplication *app, gpointer unused) {
    GtkWindow *existing = gtk_application_get_active_window(app);
    if (existing) {
        gtk_window_present(existing);
        return;
    }
    GtkWidget *window = gtk_application_window_new(app);
    gtk_window_set_title(GTK_WINDOW(window), "LLM 服务控制台 · llm-ctl Studio");
    gtk_window_set_default_size(GTK_WINDOW(window), 1280, 820);
    gtk_window_set_icon_from_file(GTK_WINDOW(window), g_getenv("CTL_ICON"), NULL);
    GtkWidget *view = webkit_web_view_new();
    WebKitSettings *prefs = webkit_web_view_get_settings(WEBKIT_WEB_VIEW(view));
    webkit_settings_set_hardware_acceleration_policy(prefs, WEBKIT_HARDWARE_ACCELERATION_POLICY_NEVER);
    GdkRGBA dark = {0.063, 0.067, 0.082, 1.0};
    webkit_web_view_set_background_color(WEBKIT_WEB_VIEW(view), &dark);
    g_signal_connect(view, "decide-policy", G_CALLBACK(navigate), NULL);
    gtk_container_add(GTK_CONTAINER(window), view);
    gtk_widget_show_all(window);
    webkit_web_view_load_uri(WEBKIT_WEB_VIEW(view), home);
}

int main(int argc, char **argv) {
    home = g_getenv("CTL_URL");
    if (!home) return 1;
    g_set_prgname("llm-ctl");
    g_set_application_name("LLM 服务控制台");
    GtkApplication *app = gtk_application_new("local.llmctl.Studio", G_APPLICATION_DEFAULT_FLAGS);
    g_signal_connect(app, "activate", G_CALLBACK(activate), NULL);
    int status = g_application_run(G_APPLICATION(app), argc, argv);
    g_object_unref(app);
    return status;
}
