/* Site-wide fix for the Tortuga theme's header image, which the theme prints
   without alt text inside a home link. Loaded from a sidebar widget. */
(function () {
  function fix() {
    var img = document.querySelector('#headimg img');
    if (img && !img.getAttribute('alt')) { img.setAttribute('alt', 'Philadelphia Weather Authority home page'); }
    var a = document.querySelector('#headimg a');
    if (a && !a.getAttribute('aria-label')) { a.setAttribute('aria-label', 'Philadelphia Weather Authority home page'); }
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', fix); } else { fix(); }
})();
