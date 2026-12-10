$(document).ready(function()
    {
        $(".js-auto-submit").change(function () {
            $(this).closest("form").submit();
        });
    }
);
